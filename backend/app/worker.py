"""Background checks. The queue is the `checks` table, so a restart loses nothing.
One worker thread per process: OCR already uses every core."""
import io
import logging
import threading

from PIL import Image
from sqlalchemy import select, update

from . import audit, notify
from .checker import ocr, rules, vision
from .config import settings
from .db import now, transaction
from .models import Check, Finding, Product, Version
from .workflow import open_review

log = logging.getLogger("worker")
MAX_ATTEMPTS = 3
_wake = threading.Event()
_stop = threading.Event()


def wake() -> None:
    _wake.set()


def to_rules(p: Product) -> rules.Product:
    return rules.Product(p.code, p.name, p.variant, p.net_quantity, p.mrp, p.ingredients, p.approved_claims)


def check_image(data: bytes, mime: str, product: rules.Product):
    """The whole check for one image. Also used by the command line export."""
    image = Image.open(io.BytesIO(data)).convert("RGB")
    lines = ocr.read(image)
    findings, unknown = rules.evaluate(lines, image, product)
    ai_status = "off: no API key is set"
    if settings.gemini_api_key:
        try:
            op = vision.ask(data, mime, unknown, product, settings.gemini_api_key, settings.gemini_model)
            if unknown:
                findings, _ = rules.evaluate(lines, image, product, op.verdicts)
            findings += vision.compare(op, product, findings)
            ai_status = f"ok: {settings.gemini_model}"
        except vision.VisionError as e:
            ai_status = f"unavailable: {e}"
    return lines, findings, ai_status


def _claim() -> int | None:
    with transaction() as db:
        check_id = db.scalar(select(Check.id).where(Check.status == "queued").order_by(Check.id).limit(1))
        if check_id is None:
            return None
        got = db.execute(update(Check).where(Check.id == check_id, Check.status == "queued").values(
            status="running", started_at=now(), attempts=Check.attempts + 1))
        return check_id if got.rowcount else None


def run_one() -> bool:
    check_id = _claim()
    if check_id is None:
        return False
    with transaction() as db:
        v = db.get(Check, check_id).version
        version_id, data, mime, product = v.id, v.image, v.mime, to_rules(v.artwork.product)
    text = None
    try:
        lines, findings, ai_status = check_image(data, mime, product)  # slow: no transaction open
        with transaction() as db:
            c = db.get(Check, check_id)
            c.status, c.finished_at, c.error, c.ai_status = "done", now(), "", ai_status
            c.ocr_lines = [l.dict() for l in lines]
            db.add_all(Finding(check_id=check_id, **f.dict()) for f in findings)
            errors = sum(f.severity == "error" for f in findings)
            v = db.get(Version, version_id)
            open_review(db, v, errors, len(findings) - errors)
            db.flush()
            db.refresh(v)
            text = notify.message(v)
    except Exception as e:
        log.exception("Check %s failed", check_id)
        with transaction() as db:
            c = db.get(Check, check_id)
            c.error = type(e).__name__
            if c.attempts < MAX_ATTEMPTS:
                c.status = "queued"
            else:
                c.status, c.finished_at = "failed", now()
                if c.version.status == "checking":
                    c.version.status = "check_failed"
                    audit.record(db, c.version.artwork_id, "check_failed", None, c.version.number, error=c.error)
                    text = notify.message(c.version)
    notify.send(text)
    return True


def _loop() -> None:
    while not _stop.is_set():
        try:
            if run_one():
                continue
        except Exception:
            log.exception("Worker error")
        _wake.wait(5)
        _wake.clear()


def start() -> None:
    with transaction() as db:  # anything left "running" was cut off by a restart
        db.execute(update(Check).where(Check.status == "running").values(status="queued"))
    _stop.clear()
    threading.Thread(target=_loop, daemon=True, name="checks").start()


def stop() -> None:
    _stop.set()
    _wake.set()
