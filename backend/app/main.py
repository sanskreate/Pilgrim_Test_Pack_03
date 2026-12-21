"""The JSON API under /api. The web pages people use are in pages.py."""
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, auth, notify, pages, seed, views, worker
from .auth import current_user
from .db import Base, engine, get_db
from .models import Artwork, Product, User
from .reports import report_rows, to_csv
from .views import load_version, user_view, version_view


@asynccontextmanager
async def lifespan(_):
    Base.metadata.create_all(engine)
    seed.run()
    worker.start()
    yield
    worker.stop()


app = FastAPI(title="Pack artwork checker", lifespan=lifespan)


@app.middleware("http")
async def headers(request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "same-origin"
    return r


# --- login ------------------------------------------------------------------
class Login(BaseModel):
    email: str
    password: str


@app.post("/api/login")
def login(body: Login, response: Response, db: Session = Depends(get_db)):
    user = auth.log_in(db, body.email, body.password)
    auth.start_session(response, user)
    return user_view(user)


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return user_view(user)


# --- artworks ---------------------------------------------------------------
@app.get("/api/products")
def products(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return [{"code": p.code, "name": p.name} for p in db.scalars(select(Product).order_by(Product.code))]


@app.get("/api/artworks")
def artworks(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return views.artwork_rows(db, user)


@app.get("/api/artworks/{artwork_id}")
def artwork(artwork_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return views.artwork_detail(db, artwork_id, user)


@app.post("/api/artworks", status_code=201)
def create_artwork(code: str = Form(), product_code: str = Form(), note: str = Form(""), file: UploadFile = File(),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"id": views.create_artwork(db, user, code, product_code, note, file).id}


@app.post("/api/artworks/{artwork_id}/versions", status_code=201)
def upload_version(artwork_id: int, note: str = Form(""), file: UploadFile = File(),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"id": views.upload_version(db, user, artwork_id, note, file).id}


@app.get("/api/versions/{version_id}/image")
def image(version_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    v = load_version(db, version_id)
    return Response(v.image, media_type=v.mime, headers={"Cache-Control": "private, max-age=86400"})


# --- review -----------------------------------------------------------------
class DecisionIn(BaseModel):
    decision: str
    comment: str = ""


class DismissIn(BaseModel):
    reason: str


@app.post("/api/versions/{version_id}/decision")
def decision(version_id: int, body: DecisionIn, tasks: BackgroundTasks,
             user: User = Depends(current_user), db: Session = Depends(get_db)):
    v = views.make_decision(db, user, version_id, body.decision, body.comment)
    tasks.add_task(notify.send, notify.message(v, body.comment))
    return version_view(v, user)


@app.post("/api/findings/{finding_id}/dismiss")
def dismiss(finding_id: int, body: DismissIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    views.dismiss_finding(db, user, finding_id, body.reason)
    return {"ok": True}


@app.post("/api/versions/{version_id}/retry-check")
def retry_check(version_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    views.retry_check(db, user, version_id)
    return {"ok": True}


# --- reports and history ----------------------------------------------------
def csv_file(rows, name: str) -> Response:
    return Response(to_csv(rows), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/versions/{version_id}/report.csv")
def version_report(version_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    v = load_version(db, version_id)
    if v.check.status != "done":
        raise HTTPException(409, "The check hasn't finished yet.")
    return csv_file(report_rows(v.artwork.code, v.check.findings), f"{v.artwork.code}_v{v.number}_check.csv")


@app.get("/api/report.csv")
def full_report(_: User = Depends(current_user), db: Session = Depends(get_db)):
    """Latest checked version of every artwork."""
    rows = []
    for a in db.scalars(select(Artwork).order_by(Artwork.code)):
        done = [v for v in a.versions if v.check.status == "done"]
        if done:
            rows += report_rows(a.code, done[-1].check.findings)
    return csv_file(rows, "check_results.csv")


@app.get("/api/history/verify")
def verify_history(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return audit.verify(db)


@app.get("/healthz")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"ok": True}


# The web pages. A page that needs a login sends the browser to /login instead.
app.include_router(pages.router)
app.add_exception_handler(pages.LoginNeeded, pages.go_to_login)
app.mount("/static", StaticFiles(directory=pages.HERE / "static"), name="static")
