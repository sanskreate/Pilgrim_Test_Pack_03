"""The HTML pages, used the way a browser does: plain form posts, then follow the redirect."""
import re

from test_workflow import A02, A02_V2, api  # noqa: F401  (api is the shared fixture)

from app import worker
from app.models import STEPS


def login(client, role):
    client.cookies.clear()
    r = client.post("/login", data={"email": f"{role.replace('_', '.')}@example.com", "password": "test-password"})
    assert r.status_code == 200 and "Log out" in r.text, r.text


def create(client, path=A02, code="A02"):
    login(client, "designer")
    files = {"file": (path.name, path.read_bytes(), "image/png")}
    r = client.post("/artworks/new", data={"code": code, "product_code": "P2", "note": "<b>first</b>"}, files=files)
    assert r.status_code == 200, r.text
    worker.run_one()
    return int(re.search(r"/artworks/(\d+)", str(r.url)).group(1))


def version_id(client, art):
    return int(re.search(r"/api/versions/(\d+)/image", client.get(f"/artworks/{art}").text).group(1))


def test_pages_need_a_login(api):
    r = api.get("/artworks/1", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/artworks/1"


def test_wrong_password_is_shown_and_next_stays_on_this_site(api):
    r = api.post("/login", data={"email": "designer@example.com", "password": "nope"})
    assert r.status_code == 401 and "Wrong email or password." in r.text
    r = api.post("/login", data={"email": "designer@example.com", "password": "test-password", "next": "//evil.example"},
                 follow_redirects=False)
    assert r.headers["location"] == "/"


def test_review_through_the_pages_from_rejection_to_ready_to_print(api):
    art = create(api)
    page = api.get(f"/artworks/{art}").text
    assert "MRP mismatch" in page and 'class="box error"' in page  # numbered box drawn on the artwork
    assert "&lt;b&gt;first&lt;/b&gt;" in page  # what people type is shown as text, never as HTML

    login(api, "design_lead")
    v1 = version_id(api, art)
    assert re.search(r'value="approve" formnovalidate\s+disabled', api.get(f"/artworks/{art}").text)
    r = api.post(f"/versions/{v1}/decision", data={"decision": "reject", "comment": ""})
    assert "A comment is required to reject." in r.text  # the error is shown on the page it came from
    assert "A comment is required" not in api.get(f"/artworks/{art}").text  # and only once
    r = api.post(f"/versions/{v1}/decision", data={"decision": "reject", "comment": "MRP must be 449"})
    assert "Changes needed" in r.text

    login(api, "designer")
    files = {"file": (A02_V2.name, A02_V2.read_bytes(), "image/png")}
    assert api.post(f"/artworks/{art}/versions", files=files).status_code == 200
    worker.run_one()
    v2 = version_id(api, art)
    assert v2 != v1
    for role in STEPS:
        login(api, role)
        r = api.post(f"/versions/{v2}/decision", data={"decision": "approve", "comment": ""})
        assert not re.search(r"class=\"error\"", r.text), r.text
    assert "Ready to print" in r.text
    assert "are intact and match the current records" in api.get("/?verify=1").text


def test_a_reviewer_dismisses_an_error_with_a_reason(api):
    art = create(api)
    login(api, "design_lead")
    page = api.get(f"/artworks/{art}").text
    finding = re.search(r"/findings/(\d+)/dismiss", page).group(1)
    v = version_id(api, art)
    r = api.post(f"/findings/{finding}/dismiss", data={"version_id": v, "reason": "no"})
    assert "Give a short reason" in r.text
    r = api.post(f"/findings/{finding}/dismiss", data={"version_id": v, "reason": "Old price, signed off by finance"})
    assert "Every error was dismissed by a reviewer" in r.text
    assert not re.search(r'value="approve" formnovalidate\s+disabled', r.text)


def test_list_filters_and_a_print_vendor_cannot_upload(api):
    create(api)
    login(api, "design_lead")
    assert "A02" in api.get("/?show=mine").text
    login(api, "print_vendor")
    page = api.get("/?show=mine").text
    assert "Nothing is waiting on you." in page and "New artwork" not in page
    files = {"file": (A02.name, A02.read_bytes(), "image/png")}
    r = api.post("/artworks/new", data={"code": "X1", "product_code": "P2"}, files=files)
    assert r.status_code == 403 and "Only a designer or design lead" in r.text
