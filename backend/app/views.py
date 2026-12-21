"""Helpers shared by the web pages (pages.py) and the JSON API (main.py)."""
import io
import json
import re

from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from . import audit, worker, workflow
from .config import settings
from .models import CAN_UPLOAD, ROLE_NAMES, STEPS, Artwork, AuditEvent, Check, Finding, Product, User, Version

FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
Image.MAX_IMAGE_PIXELS = 50_000_000
BUSY = "Someone else just updated this version. Refresh and try again."


def iso(d):
    return d.isoformat() if d else None


def user_view(u: User) -> dict:
    return {"id": u.id, "name": u.name, "role": u.role, "role_name": ROLE_NAMES[u.role],
            "can_upload": u.role in CAN_UPLOAD}


def version_view(v: Version, user: User) -> dict:
    """Everything a page needs to show one version, as seen by this user."""
    decided = {d.step: d for d in v.decisions}
    steps = []
    for i, role in enumerate(STEPS):
        d = decided.get(i)
        current = v.status == "in_review" and v.step == i
        state = {"approve": "approved", "reject": "rejected"}[d.decision] if d else "current" if current else "pending"
        steps.append({
            "role": role, "name": ROLE_NAMES[role], "state": state,
            "actor": d.actor.name if d else None, "comment": d.comment if d else "",
            "started_at": iso(d.started_at if d else v.step_started_at if current else None),
            "decided_at": iso(d.decided_at if d else None)})
    c = v.check
    findings = [{"id": f.id, "error_type": f.error_type, "rule": f.rule, "severity": f.severity, "source": f.source,
                 "detail": f.detail, "box": f.box, "dismissed_by": f.dismisser.name if f.dismisser else None,
                 "dismiss_reason": f.dismiss_reason} for f in c.findings]
    your_turn = v.status == "in_review" and user.role == STEPS[v.step]
    return {"id": v.id, "number": v.number, "filename": v.filename, "note": v.note, "sha256": v.sha256,
            "uploaded_by": v.uploader.name, "uploaded_at": iso(v.uploaded_at), "status": v.status, "steps": steps,
            "waiting_on": ROLE_NAMES[STEPS[v.step]] if v.status == "in_review" else None,
            "waiting_since": iso(v.step_started_at) if v.status == "in_review" else None,
            "check": {"status": c.status, "ai_status": c.ai_status, "attempts": c.attempts, "error": c.error,
                      "started_at": iso(c.started_at), "finished_at": iso(c.finished_at)},
            "findings": findings,
            "open_errors": sum(f["severity"] == "error" and not f["dismissed_by"] for f in findings),
            "can_review": your_turn and v.uploaded_by != user.id,
            "own_upload": your_turn and v.uploaded_by == user.id}


VERSION_LOADS = (selectinload(Version.check).selectinload(Check.findings).selectinload(Finding.dismisser),
                 selectinload(Version.decisions), selectinload(Version.uploader))


def load_version(db: Session, version_id: int) -> Version:
    v = db.get(Version, version_id, options=VERSION_LOADS)
    if not v:
        raise HTTPException(404, "Version not found.")
    return v


def read_upload(file: UploadFile) -> tuple[bytes, str]:
    limit = settings.max_upload_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"The file is larger than {settings.max_upload_mb} MB.")
    try:
        with Image.open(io.BytesIO(data)) as im:  # trust the content, not the file name
            fmt, size = im.format, im.size
            if fmt in FORMATS:
                im.load()
    except Exception:
        raise HTTPException(415, "This isn't a readable image. Upload a PNG, JPG or WebP.")
    if fmt not in FORMATS:
        raise HTTPException(415, "Upload a PNG, JPG or WebP image.")
    if min(size) < 300:
        raise HTTPException(422, "The image is too small to read. Export it at a higher resolution.")
    return data, FORMATS[fmt]


def require_uploader(user: User) -> None:
    if user.role not in CAN_UPLOAD:
        raise HTTPException(403, "Only a designer or design lead can upload artwork.")


def save(db: Session, conflict: str) -> None:
    """Commit before replying. Database constraints catch anything that raced past the checks."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, conflict)


# --- actions, used by both the pages and the API -----------------------------
def artwork_rows(db: Session, user: User) -> list[dict]:
    """One row per artwork, describing its newest version."""
    rows = db.scalars(select(Artwork).order_by(Artwork.code).options(
        selectinload(Artwork.product), selectinload(Artwork.versions).options(*VERSION_LOADS)))
    keep = ("number", "status", "waiting_on", "waiting_since", "open_errors", "can_review", "uploaded_at")
    out = []
    for a in rows:
        v = version_view(a.versions[-1], user)
        ready = next((x.number for x in a.versions if x.status == "ready_to_print"), None)
        out.append({"id": a.id, "code": a.code, "product": a.product.name, "ready_version": ready,
                    **{k: v[k] for k in keep}})
    return out


def artwork_detail(db: Session, artwork_id: int, user: User) -> dict:
    """One artwork: every version, newest first, and its history, newest first."""
    a = db.get(Artwork, artwork_id, options=[selectinload(Artwork.versions).options(*VERSION_LOADS)])
    if not a:
        raise HTTPException(404, "Artwork not found.")
    events = db.scalars(select(AuditEvent).where(AuditEvent.artwork_id == a.id).order_by(AuditEvent.id.desc()))
    return {"id": a.id, "code": a.code, "product": {"code": a.product.code, "name": a.product.name},
            "versions": [version_view(v, user) for v in reversed(a.versions)],
            "history": [{"id": e.id, "hash": e.hash, **json.loads(e.payload)} for e in events]}


def create_artwork(db: Session, user: User, code: str, product_code: str, note: str, file: UploadFile) -> Artwork:
    require_uploader(user)
    code = code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,39}", code):
        raise HTTPException(422, "Use letters, numbers, - and _ for the artwork code.")
    if not db.get(Product, product_code):
        raise HTTPException(422, "Choose a product from the list.")
    if db.scalar(select(Artwork.id).where(Artwork.code == code)):
        raise HTTPException(409, f"{code} already exists. Open it and upload a new version there.")
    data, mime = read_upload(file)
    a = Artwork(code=code, product_code=product_code)
    db.add(a)
    db.flush()
    workflow.add_version(db, a, user, data, mime, file.filename or "artwork", note)
    save(db, f"{code} was just created by someone else. Refresh and try again.")
    worker.wake()
    return a


def upload_version(db: Session, user: User, artwork_id: int, note: str, file: UploadFile) -> Version:
    require_uploader(user)
    a = db.get(Artwork, artwork_id)
    if not a:
        raise HTTPException(404, "Artwork not found.")
    data, mime = read_upload(file)
    v = workflow.add_version(db, a, user, data, mime, file.filename or "artwork", note)
    save(db, "Someone else uploaded a version at the same moment. Refresh and try again.")
    worker.wake()
    return v


def make_decision(db: Session, user: User, version_id: int, decision: str, comment: str) -> Version:
    if decision not in ("approve", "reject"):
        raise HTTPException(422, "Decision must be approve or reject.")
    v = load_version(db, version_id)
    workflow.decide(db, v, user, decision, comment)
    save(db, BUSY)
    db.refresh(v)
    return v


def dismiss_finding(db: Session, user: User, finding_id: int, reason: str) -> Version:
    f = db.get(Finding, finding_id)
    if not f:
        raise HTTPException(404, "Finding not found.")
    v = load_version(db, db.get(Check, f.check_id).version_id)
    workflow.dismiss(db, f, v, user, reason)
    save(db, BUSY)
    return v


def retry_check(db: Session, user: User, version_id: int) -> Version:
    v = load_version(db, version_id)
    if v.status != "check_failed":
        raise HTTPException(409, "Only a failed check can be retried.")
    v.status, v.check.status, v.check.attempts = "checking", "queued", 0
    audit.record(db, v.artwork_id, "check_retried", user, v.number)
    save(db, BUSY)
    worker.wake()
    return v
