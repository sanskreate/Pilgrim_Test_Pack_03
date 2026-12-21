"""Tamper-evident history.

Three layers: (1) database triggers refuse UPDATE/DELETE, (2) each event's HMAC
covers the previous event's hash, so a changed or removed row breaks the chain,
(3) the HMAC key lives outside the database, so someone with only database
access can't rebuild a valid chain.
"""
import hashlib
import hmac
import json

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .config import settings
from .db import now
from .models import STEPS, Artwork, AuditEvent, Decision, User, Version

GENESIS = "0" * 64


def _hash(prev: str, payload: str) -> str:
    return hmac.new(settings.audit_secret.encode(), f"{prev}\n{payload}".encode(), hashlib.sha256).hexdigest()


def record(db: Session, artwork_id: int, action: str, actor: User | None, version: int | None = None, **data) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7203)"))  # one writer at a time
    last = db.scalar(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1))
    prev = last.hash if last else GENESIS
    payload = json.dumps({
        "artwork_id": artwork_id, "version": version, "action": action, "at": now().isoformat(),
        "actor_id": actor.id if actor else None, "actor": actor.name if actor else "System",
        "role": actor.role if actor else "system", **data}, sort_keys=True, ensure_ascii=False)
    db.add(AuditEvent(artwork_id=artwork_id, payload=payload, prev_hash=prev, hash=_hash(prev, payload)))
    db.flush()


def verify(db: Session) -> dict:
    """Re-computes the whole chain, then checks the live tables agree with it."""
    problems: list[str] = []
    prev, decided, uploaded, finished = GENESIS, {}, {}, {}
    count = 0
    for e in db.scalars(select(AuditEvent).order_by(AuditEvent.id)):
        count += 1
        if e.prev_hash != prev or not hmac.compare_digest(e.hash, _hash(e.prev_hash, e.payload)):
            problems.append(f"History event {e.id} was changed, or an event before it was removed.")
            break
        prev = e.hash
        p = json.loads(e.payload)
        key = (p["artwork_id"], p["version"])
        if p["action"] in ("approve", "reject"):
            decided[(*key, p["step"])] = (p["action"], p["actor_id"], p["comment"])
        elif p["action"] == "uploaded":
            uploaded[key] = p["sha256"]
        if p["action"] == "ready_to_print":
            finished[key] = True
    if not problems:
        codes = dict(db.execute(select(Artwork.id, Artwork.code)).all())
        live = {}
        rows = db.execute(select(Version.artwork_id, Version.number, Decision).join(Decision, Decision.version_id == Version.id))
        for art, number, d in rows:
            live[(art, number, STEPS[d.step])] = (d.decision, d.actor_id, d.comment)
        for k in decided.keys() | live.keys():
            if decided.get(k) != live.get(k):
                problems.append(f"{codes.get(k[0], k[0])} v{k[1]}: the {k[2]} decision does not match the history.")
        for v in db.scalars(select(Version)):
            key, name = (v.artwork_id, v.number), f"{codes[v.artwork_id]} v{v.number}"
            if not (uploaded.get(key) == v.sha256 == hashlib.sha256(v.image).hexdigest()):
                problems.append(f"{name}: the stored image is not the one that was uploaded.")
            if v.status == "ready_to_print" and key not in finished:
                problems.append(f"{name}: marked ready to print without the approvals in the history.")
    return {"ok": not problems, "events": count, "head": prev, "problems": problems}
