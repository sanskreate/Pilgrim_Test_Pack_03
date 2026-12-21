"""The web pages people use. Each page is a plain HTML template in templates/, filled in here.

Every button is an ordinary HTML form. It posts to one of the routes below, which does the work and then sends
the browser back to the page, with a message if something went wrong. There is no JavaScript.
"""
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, auth, notify, views
from .db import get_db
from .models import CAN_UPLOAD, ROLE_NAMES, Product, User, Version

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
router = APIRouter()

IST = timezone(timedelta(hours=5, minutes=30))
STATUS = {"checking": "Checking", "check_failed": "Check failed", "in_review": "In review",
          "rejected": "Changes needed", "ready_to_print": "Ready to print", "superseded": "Replaced"}
FILTERS = {"all": "All", "mine": "Waiting on you", "review": "In review", "changes": "Changes needed",
           "ready": "Ready to print"}
FLASH = "flash"  # a short-lived cookie that carries one error message to the next page


# --- small helpers the templates use ------------------------------------------
def _time(value) -> datetime:
    d = datetime.fromisoformat(value) if isinstance(value, str) else value
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def when(value) -> str:
    """19 Dec, 2:05 pm (India time)"""
    d = _time(value).astimezone(IST)
    return f"{d.day} {d:%b}, {d:%I:%M %p}".replace(", 0", ", ").replace("AM", "am").replace("PM", "pm")


def took(start, end=None) -> str:
    """How long from start to end, or to now: 40 sec, 12 min, 3 h 5 min, 2 d 4 h."""
    s = max(0, ((_time(end) if end else datetime.now(timezone.utc)) - _time(start)).total_seconds())
    if s < 60:
        return f"{round(s)} sec"
    if s < 3600:
        return f"{round(s / 60)} min"
    if s < 86400:
        return f"{int(s // 3600)} h {round(s % 3600 / 60)} min"
    return f"{int(s // 86400)} d {round(s % 86400 / 3600)} h"


def label(code: str) -> str:
    """MRP_MISMATCH -> MRP mismatch"""
    words = code.replace("_", " ").lower().split()
    words = [w.upper() if w in ("mrp", "mfg", "ai") else w for w in words]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


templates.env.filters.update(when=when, took=took, label=label)
templates.env.globals.update(STATUS=STATUS, ROLE_NAMES=ROLE_NAMES, plural=plural)


def page(request: Request, name: str, user: User | None, status_code: int = 200, **context):
    """Show a template. Any message left by the last action is shown once, then cleared."""
    error = context.pop("error", "") or unquote(request.cookies.get(FLASH, ""))
    response = templates.TemplateResponse(request, name, {"user": user, "error": error, **context},
                                          status_code=status_code)
    if FLASH in request.cookies:
        response.delete_cookie(FLASH)
    return response


def go(url: str, error: str = "") -> RedirectResponse:
    """Send the browser to another page, with an error message to show there if there is one."""
    response = RedirectResponse(url, status_code=303)
    if error:
        response.set_cookie(FLASH, quote(error), max_age=60, httponly=True, samesite="lax")
    return response


class LoginNeeded(Exception):
    """Raised when a page needs a logged-in user. main.py turns it into a trip to the login page."""


def signed_in(request: Request, session: str | None = Cookie(None), db: Session = Depends(get_db)) -> User:
    user = auth.user_from_cookie(session, db)
    if not user:
        raise LoginNeeded(request.url.path)
    return user


def go_to_login(request: Request, exc: LoginNeeded) -> RedirectResponse:
    return RedirectResponse(f"/login?next={quote(str(exc))}", status_code=303)


def safe_next(url: str) -> str:
    """Only go back to a page on this site after logging in."""
    return url if url.startswith("/") and not url.startswith("//") else "/"


# --- logging in and out ----------------------------------------------------
@router.get("/login")
def login_page(request: Request, next: str = "/", session: str | None = Cookie(None), db: Session = Depends(get_db)):
    if auth.user_from_cookie(session, db):
        return go(safe_next(next))
    return page(request, "login.html", None, next=next)


@router.post("/login")
def login(request: Request, email: str = Form(), password: str = Form(), next: str = Form("/"),
          db: Session = Depends(get_db)):
    try:
        user = auth.log_in(db, email, password)
    except HTTPException as e:
        return page(request, "login.html", None, status_code=e.status_code, error=e.detail, next=next, email=email)
    response = go(safe_next(next))
    auth.start_session(response, user)
    return response


@router.post("/logout")
def logout():
    response = go("/login")
    response.delete_cookie(auth.COOKIE)
    return response


# --- the list of artworks --------------------------------------------------
def shown_under(show: str, row: dict, user: User) -> bool:
    """Which filter tabs a row appears under."""
    if show == "mine":
        return row["can_review"] or (user.role in CAN_UPLOAD and row["status"] in ("rejected", "check_failed"))
    if show == "review":
        return row["status"] in ("in_review", "checking")
    if show == "changes":
        return row["status"] in ("rejected", "check_failed")
    if show == "ready":
        return row["ready_version"] is not None
    return True


@router.get("/")
def list_page(request: Request, show: str = "all", verify: bool = False,
              user: User = Depends(signed_in), db: Session = Depends(get_db)):
    show = show if show in FILTERS else "all"
    rows = views.artwork_rows(db, user)
    for r in rows:
        r["waiting"] = "You" if r["can_review"] else r["waiting_on"] or ("Designer" if r["status"] == "rejected" else "")
    return page(request, "list.html", user, rows=[r for r in rows if shown_under(show, r, user)], total=len(rows),
                show=show, filters=FILTERS, counts={f: sum(shown_under(f, r, user) for r in rows) for f in FILTERS},
                proof=audit.verify(db) if verify else None,
                refresh=5 if any(r["status"] == "checking" for r in rows) else 0)


# --- adding artwork --------------------------------------------------------
@router.get("/artworks/new")
def new_artwork_page(request: Request, user: User = Depends(signed_in), db: Session = Depends(get_db)):
    products = db.scalars(select(Product).order_by(Product.code)).all()
    return page(request, "new.html", user, products=products, form={})


@router.post("/artworks/new")
def new_artwork(request: Request, code: str = Form(""), product_code: str = Form(""), note: str = Form(""),
                file: UploadFile = File(), user: User = Depends(signed_in), db: Session = Depends(get_db)):
    try:
        a = views.create_artwork(db, user, code, product_code, note, file)
    except HTTPException as e:
        db.rollback()
        products = db.scalars(select(Product).order_by(Product.code)).all()
        return page(request, "new.html", user, status_code=e.status_code, error=e.detail, products=products,
                    form={"code": code, "product_code": product_code, "note": note})
    return go(f"/artworks/{a.id}")


@router.post("/artworks/{artwork_id}/versions")
def new_version(artwork_id: int, note: str = Form(""), file: UploadFile = File(),
                user: User = Depends(signed_in), db: Session = Depends(get_db)):
    try:
        views.upload_version(db, user, artwork_id, note, file)
    except HTTPException as e:
        return go(f"/artworks/{artwork_id}", e.detail)
    return go(f"/artworks/{artwork_id}")


# --- one artwork -----------------------------------------------------------
def describe(e: dict) -> str:
    """One line of the history, in words."""
    match e["action"]:
        case "uploaded":
            return f"uploaded {e['filename']}"
        case "check_finished":
            return f"finished the check: {plural(e['errors'], 'error')}, {plural(e['warnings'], 'warning')}"
        case "check_failed":
            return "could not finish the check"
        case "check_retried":
            return "restarted the check"
        case "approve":
            return "approved"
        case "reject":
            return "rejected"
        case "finding_dismissed":
            return f'dismissed "{e["finding"]}"'
        case "superseded":
            return "closed this version"
        case "ready_to_print":
            return "marked it ready to print, with all five approvals in"
    return e["action"]


def boxes(db: Session, v: dict) -> list[dict]:
    """Where to draw each numbered box on the artwork, as percentages of the image, so it scales with the page."""
    marked = [f for f in v["findings"] if f["box"] and not f["dismissed_by"]]
    if not marked:
        return []
    with Image.open(io.BytesIO(db.get(Version, v["id"]).image)) as im:
        width, height = im.size
    out = []
    for f in marked:
        x, y, w, h = f["box"]
        out.append({"n": f["n"], "severity": f["severity"],
                    "left": (x - 5) / width * 100, "top": (y - 4) / height * 100,
                    "width": (w + 10) / width * 100, "height": (h + 8) / height * 100})
    return out


@router.get("/artworks/{artwork_id}")
def artwork_page(request: Request, artwork_id: int, v: int | None = None,
                 user: User = Depends(signed_in), db: Session = Depends(get_db)):
    try:
        art = views.artwork_detail(db, artwork_id, user)
    except HTTPException as e:
        return page(request, "message.html", user, status_code=e.status_code, error=e.detail)
    versions = art["versions"]  # newest first
    version = next((x for x in versions if x["id"] == v), versions[0])
    # Errors first, then warnings. Each gets a number that also appears on its box on the artwork.
    version["findings"].sort(key=lambda f: f["severity"] != "error")
    for n, f in enumerate(version["findings"], start=1):
        f["n"] = n
    for e in art["history"]:
        e["text"] = describe(e)
    check = version["check"]
    return page(request, "artwork.html", user, art=art, v=version, boxes=boxes(db, version),
                ready=next((x for x in versions if x["status"] == "ready_to_print"), None),
                errors=[f for f in version["findings"] if f["severity"] == "error"],
                can_upload=user.role in CAN_UPLOAD,
                refresh=4 if check["status"] not in ("done", "failed") else 0)


@router.post("/versions/{version_id}/decision")
def decision(version_id: int, tasks: BackgroundTasks, decision: str = Form(), comment: str = Form(""),
             user: User = Depends(signed_in), db: Session = Depends(get_db)):
    try:
        v = views.make_decision(db, user, version_id, decision, comment)
    except HTTPException as e:
        return go(back_to(db, version_id), e.detail)
    tasks.add_task(notify.send, notify.message(v, comment))
    return go(back_to(db, version_id))


@router.post("/findings/{finding_id}/dismiss")
def dismiss(finding_id: int, version_id: int = Form(), reason: str = Form(""),
            user: User = Depends(signed_in), db: Session = Depends(get_db)):
    try:
        views.dismiss_finding(db, user, finding_id, reason)
    except HTTPException as e:
        return go(back_to(db, version_id), e.detail)
    return go(back_to(db, version_id))


@router.post("/versions/{version_id}/retry")
def retry(version_id: int, user: User = Depends(signed_in), db: Session = Depends(get_db)):
    try:
        views.retry_check(db, user, version_id)
    except HTTPException as e:
        return go(back_to(db, version_id), e.detail)
    return go(back_to(db, version_id))


def back_to(db: Session, version_id: int) -> str:
    """The page showing this version."""
    db.rollback()  # drop anything a failed action left half done
    v = db.get(Version, version_id)
    return f"/artworks/{v.artwork_id}?v={v.id}" if v else "/"
