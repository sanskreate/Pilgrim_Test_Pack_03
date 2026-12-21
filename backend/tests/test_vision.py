import json

import httpx
import pytest

from app.checker import vision
from app.checker.rules import Finding, Product

P = Product("P1", "Red Vine Face Serum", "", "30 ml", 649, ["Aqua"], ["Boosts radiance"])


def reply(claims=(), **fields):
    data = {"product_name": P.name, "net_quantity": "30 ml", "mrp": "MRP Rs 649.00", "claims": list(claims), **fields}
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(data)}]}}]})


def ask(responses, claims=()):
    it = iter(responses)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: next(it)))
    return vision.ask(b"img", "image/png", list(claims), P, "key", "model", client, wait=lambda s: None)


def test_retries_when_rate_limited():
    assert ask([httpx.Response(429), httpx.Response(503), reply()]).fields["net_quantity"] == "30 ml"


def test_gives_up_cleanly():
    with pytest.raises(vision.VisionError, match="429"):
        ask([httpx.Response(429)] * 3)
    with pytest.raises(vision.VisionError, match="403"):
        ask([httpx.Response(403)])
    with pytest.raises(vision.VisionError, match="unexpected"):
        ask([httpx.Response(200, json={"candidates": []}) for _ in range(3)])


def test_same_meaning_must_name_a_real_approved_claim():
    c = {"claim": "Cures acne", "same_meaning": True, "matches": "Made-up claim", "reason": "x"}
    assert not ask([reply([c])], ["Cures acne"]).verdicts["Cures acne"].same_meaning


def test_disagreement_becomes_a_warning():
    op = ask([reply(mrp="MRP Rs 699")])
    assert [(f.error_type, f.severity) for f in vision.compare(op, P, [])] == [("READERS_DISAGREE", "warning")]
    assert vision.compare(op, P, [Finding("MRP_MISMATCH", "1.3", "")]) == []
