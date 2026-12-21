"""End-to-end through the API: upload, check, reject, revise, approve, tamper."""
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app import worker
from app.checker.ocr import Line
from app.db import Base, engine
from app.main import app
from app.models import STEPS

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "data/artworks"
OCR = json.loads((Path(__file__).parent / "fixtures/ocr.json").read_text(encoding="utf-8"))
A02, A02_V2, A01 = (ART / OCR[k]["file"] for k in ("A02", "A02_v2", "A01"))
BY_PIXELS = {Image.open(ART / v["file"]).convert("RGB").tobytes(): v["lines"] for v in OCR.values()}


@pytest.fixture
def api(monkeypatch):
    """A fresh database, with saved OCR output in place of the slow engine."""
    monkeypatch.setattr(worker.ocr, "read", lambda im: [Line(**l) for l in BY_PIXELS[im.tobytes()]])
    monkeypatch.setattr(worker, "start", lambda: None)  # tests run the queue themselves
    Base.metadata.drop_all(engine)
    with TestClient(app) as c:
        yield c


def login(api, role):
    r = api.post("/api/login", json={"email": f"{role.replace('_', '.')}@example.com", "password": "test-password"})
    assert r.status_code == 200, r.text


def upload(api, path, role="designer", artwork=None, code="A02", product="P2"):
    login(api, role)
    files = {"file": (path.name, path.read_bytes(), "image/png")}
    if artwork:
        return api.post(f"/api/artworks/{artwork}/versions", files=files)
    return api.post("/api/artworks", files=files, data={"code": code, "product_code": product})


def latest(api, artwork):
    return api.get(f"/api/artworks/{artwork}").json()["versions"][0]


def decide(api, role, version, decision, comment=""):
    login(api, role)
    return api.post(f"/api/versions/{version}/decision", json={"decision": decision, "comment": comment})


def approve_all(api, version):
    for role in STEPS:
        r = decide(api, role, version, "approve")
        assert r.status_code == 200, r.text
    return r.json()


def start(api, path=A02_V2, **kw):
    art = upload(api, path, **kw).json()["id"]
    assert worker.run_one()
    return art, latest(api, art)


def test_full_review_from_v1_rejection_to_ready_to_print(api):
    art, v1 = start(api, A02)
    assert [f["error_type"] for f in v1["findings"]] == ["MRP_MISMATCH"]
    r = decide(api, "design_lead", v1["id"], "approve")
    assert r.status_code == 409 and "still open" in r.json()["detail"]
    assert decide(api, "design_lead", v1["id"], "reject").status_code == 422  # comment required
    assert decide(api, "design_lead", v1["id"], "reject", "MRP must be 449").status_code == 200

    assert upload(api, A02_V2, artwork=art).status_code == 201
    worker.run_one()
    v2 = latest(api, art)
    assert v2["number"] == 2 and v2["waiting_on"] == "Design lead" and v2["open_errors"] == 0
    done = approve_all(api, v2["id"])
    assert done["status"] == "ready_to_print"
    assert all(s["started_at"] and s["decided_at"] and s["actor"] for s in done["steps"])
    actions = [h["action"] for h in api.get(f"/api/artworks/{art}").json()["history"]][::-1]
    assert actions == ["uploaded", "check_finished", "reject", "uploaded", "check_finished",
                       *["approve"] * 5, "ready_to_print"]
    assert api.get("/api/history/verify").json()["ok"]


def test_steps_cannot_be_skipped_or_taken_by_others(api):
    _, v = start(api)
    for role in ("designer", "brand_manager", "regulatory", "quality", "print_vendor"):
        assert decide(api, role, v["id"], "approve").status_code == 403
    assert decide(api, "design_lead", v["id"], "approve").status_code == 200
    assert decide(api, "design_lead", v["id"], "approve").status_code == 403


def test_uploader_cannot_approve_own_version(api):
    _, v = start(api, role="design_lead")
    r = decide(api, "design_lead", v["id"], "approve")
    assert r.status_code == 403 and "You uploaded" in r.json()["detail"]


def test_only_design_can_upload_and_login_is_required(api):
    assert api.get("/api/artworks").status_code == 401
    assert upload(api, A02, role="regulatory").status_code == 403


def test_nothing_can_be_approved_before_the_check_finishes(api):
    art = upload(api, A02_V2).json()["id"]
    assert decide(api, "design_lead", latest(api, art)["id"], "approve").status_code == 409


def test_new_version_restarts_approvals_and_old_one_closes(api):
    art, v1 = start(api, A02)
    upload(api, A02_V2, artwork=art)
    assert decide(api, "design_lead", v1["id"], "reject", "late").status_code == 409
    worker.run_one()
    versions = api.get(f"/api/artworks/{art}").json()["versions"]
    assert [v["status"] for v in versions] == ["in_review", "superseded"]


def test_ready_version_stays_until_the_next_one_is_fully_approved(api):
    art, v1 = start(api)
    approve_all(api, v1["id"])
    buf = io.BytesIO()
    Image.open(A02_V2).convert("RGB").save(buf, "PNG", compress_level=1)  # same picture, different file
    login(api, "designer")
    api.post(f"/api/artworks/{art}/versions", files={"file": ("v2.png", buf.getvalue(), "image/png")})
    worker.run_one()

    def statuses():
        return [v["status"] for v in api.get(f"/api/artworks/{art}").json()["versions"]]

    assert statuses() == ["in_review", "ready_to_print"]
    approve_all(api, latest(api, art)["id"])
    assert statuses() == ["ready_to_print", "superseded"]


def test_dismissing_a_finding_needs_a_reason_and_is_recorded(api):
    art, v = start(api, A02)
    url = f"/api/findings/{v['findings'][0]['id']}/dismiss"
    login(api, "quality")
    assert api.post(url, json={"reason": "not my turn yet"}).status_code == 403
    login(api, "design_lead")
    assert api.post(url, json={"reason": " "}).status_code == 422
    assert api.post(url, json={"reason": "Price change approved"}).status_code == 200
    assert decide(api, "design_lead", v["id"], "approve").status_code == 200
    assert any(h["action"] == "finding_dismissed" for h in api.get(f"/api/artworks/{art}").json()["history"])


def test_same_file_twice_is_refused(api):
    art, _ = start(api, A02)
    assert upload(api, A02, artwork=art).status_code == 409


def test_bad_files_are_refused(api):
    login(api, "designer")
    r = api.post("/api/artworks", files={"file": ("x.png", b"not an image", "image/png")},
                 data={"code": "X1", "product_code": "P1"})
    assert r.status_code == 415


def test_failed_check_retries_then_can_be_rerun(api, monkeypatch):
    art = upload(api, A02_V2).json()["id"]
    real = worker.check_image
    monkeypatch.setattr(worker, "check_image", lambda *a: 1 / 0)
    for _ in range(3):
        assert worker.run_one()
    v = latest(api, art)
    assert v["status"] == "check_failed" and v["check"]["attempts"] == 3
    monkeypatch.setattr(worker, "check_image", real)
    assert api.post(f"/api/versions/{v['id']}/retry-check").status_code == 200
    worker.run_one()
    assert latest(api, art)["status"] == "in_review"


def test_report_format(api):
    _, v = start(api, A01, code="A01", product="P1")
    body = api.get(f"/api/versions/{v['id']}/report.csv").text
    assert body == "artwork,error_type,detail\nA01,NONE,No problems found\n"


@pytest.mark.parametrize("sql", ["UPDATE audit_events SET payload = '{}'", "DELETE FROM audit_events",
                                 "UPDATE decisions SET decision = 'approve'", "DELETE FROM decisions"])
def test_database_refuses_to_change_history(api, sql):
    _, v = start(api)
    decide(api, "design_lead", v["id"], "reject", "no")
    with pytest.raises(Exception, match="append-only"), engine.begin() as c:
        c.execute(text(sql))


def drop_guard(c, table):
    """What an attacker with full database access would do first."""
    if engine.dialect.name == "sqlite":
        c.execute(text(f"DROP TRIGGER {table}_no_update"))
    else:
        c.execute(text(f"DROP TRIGGER {table}_append_only ON {table}"))


def test_tampering_is_detected_even_with_the_triggers_removed(api):
    _, v = start(api)
    decide(api, "design_lead", v["id"], "reject", "Wrong font")
    with engine.begin() as c:
        drop_guard(c, "audit_events")
        c.execute(text("UPDATE audit_events SET payload = replace(payload, 'Wrong font', 'Looks good')"))
    assert not api.get("/api/history/verify").json()["ok"]


def test_editing_a_decision_or_status_is_detected(api):
    _, v = start(api)
    decide(api, "design_lead", v["id"], "reject", "Wrong font")
    with engine.begin() as c:
        drop_guard(c, "decisions")
        c.execute(text("UPDATE decisions SET decision = 'approve'"))
        c.execute(text("UPDATE versions SET status = 'ready_to_print'"))
    problems = " ".join(api.get("/api/history/verify").json()["problems"])
    assert "does not match the history" in problems and "without the approvals" in problems
