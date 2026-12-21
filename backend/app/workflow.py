"""The approval chain. All permission and order rules live here, on the server."""
import hashlib

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import audit
from .db import now
from .models import CAN_UPLOAD, ROLE_NAMES, STEPS, Artwork, Check, Decision, Finding, User, Version

OPEN = ("checking", "check_failed", "in_review")


def add_version(db: Session, artwork: Artwork, user: User, image: bytes, mime: str, filename: str, note: str) -> Version:
    if user.role not in CAN_UPLOAD:
        raise HTTPException(403, "Only a designer or design lead can upload artwork.")
    sha = hashlib.sha256(image).hexdigest()
    same = db.scalar(select(Version.number).where(Version.artwork_id == artwork.id, Version.sha256 == sha))
    if same:
        raise HTTPException(409, f"This is the same file as v{same}. Upload the changed artwork.")
    # Older unfinished versions stop here. A ready-to-print version stays valid
    # until this one has every approval, so a draft can't pull a live pack.
    for old in db.scalars(select(Version).where(Version.artwork_id == artwork.id, Version.status.in_(OPEN))):
        old.status = "superseded"
        audit.record(db, artwork.id, "superseded", None, old.number, reason="A newer version was uploaded.")
    number = (db.scalar(select(func.max(Version.number)).where(Version.artwork_id == artwork.id)) or 0) + 1
    v = Version(artwork_id=artwork.id, number=number, filename=filename[:255], mime=mime, image=image, sha256=sha,
                note=note, uploaded_by=user.id, status="checking")
    db.add(v)
    db.flush()
    db.add(Check(version_id=v.id))
    audit.record(db, artwork.id, "uploaded", user, number, filename=v.filename, sha256=sha, note=note)
    return v


def open_review(db: Session, v: Version, errors: int, warnings: int) -> None:
    """Called when the automated check finishes. It only starts the human review."""
    moved = db.execute(update(Version).where(Version.id == v.id, Version.status == "checking")
                       .values(status="in_review", step=0, step_started_at=now()))
    if moved.rowcount:  # 0 means a newer version replaced this one meanwhile
        audit.record(db, v.artwork_id, "check_finished", None, v.number, errors=errors, warnings=warnings)


def _require_turn(v: Version, user: User) -> None:
    if v.status != "in_review":
        raise HTTPException(409, f"This version is not in review (it is {v.status.replace('_', ' ')}).")
    if v.uploaded_by == user.id:
        raise HTTPException(403, "You uploaded this version, so you can't review it.")
    if user.role != STEPS[v.step]:
        raise HTTPException(403, f"It is the {ROLE_NAMES[STEPS[v.step]]}'s turn. You are {ROLE_NAMES[user.role]}.")


def open_errors(db: Session, v: Version) -> int:
    return db.scalar(select(func.count(Finding.id)).join(Check, Check.id == Finding.check_id).where(
        Check.version_id == v.id, Finding.severity == "error", Finding.dismissed_by.is_(None)))


def decide(db: Session, v: Version, user: User, decision: str, comment: str) -> Version:
    _require_turn(v, user)
    comment, step = comment.strip(), v.step
    if decision == "reject" and not comment:
        raise HTTPException(422, "Say what needs to change. A comment is required to reject.")
    if decision == "approve" and (n := open_errors(db, v)):
        raise HTTPException(409, f"{n} error(s) are still open. Reject the version, or dismiss each one with a reason.")
    at, last = now(), step == len(STEPS) - 1
    started = v.step_started_at
    if decision == "reject":
        values = {"status": "rejected"}
    elif last:
        values = {"status": "ready_to_print"}
        for old in db.scalars(select(Version).where(Version.artwork_id == v.artwork_id, Version.status == "ready_to_print")):
            db.execute(update(Version).where(Version.id == old.id).values(status="superseded"))
            audit.record(db, v.artwork_id, "superseded", None, old.number, reason=f"v{v.number} is now ready to print.")
    else:
        values = {"step": step + 1, "step_started_at": at}
    # Only moves if nobody else decided this step first.
    moved = db.execute(update(Version).where(Version.id == v.id, Version.status == "in_review", Version.step == step)
                       .values(**values).execution_options(synchronize_session=False))
    if not moved.rowcount:
        raise HTTPException(409, "Someone else just updated this version. Refresh and try again.")
    db.add(Decision(version_id=v.id, step=step, actor_id=user.id, decision=decision, comment=comment,
                    started_at=started, decided_at=at))
    audit.record(db, v.artwork_id, decision, user, v.number, step=STEPS[step], comment=comment)
    if values.get("status") == "ready_to_print":
        audit.record(db, v.artwork_id, "ready_to_print", None, v.number)
    db.refresh(v)
    return v


def dismiss(db: Session, f: Finding, v: Version, user: User, reason: str) -> None:
    _require_turn(v, user)
    reason = reason.strip()
    if len(reason) < 5:
        raise HTTPException(422, "Give a short reason so the next reviewer understands.")
    if f.dismissed_by:
        raise HTTPException(409, "This finding is already dismissed.")
    f.dismissed_by, f.dismiss_reason = user.id, reason
    audit.record(db, v.artwork_id, "finding_dismissed", user, v.number, finding=f"{f.error_type}: {f.detail}", reason=reason)
