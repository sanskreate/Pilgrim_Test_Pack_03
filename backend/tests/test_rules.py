import json
from pathlib import Path

import pytest
from PIL import Image

from app.checker import master, rules
from app.checker.ocr import Line
from app.checker.rules import ClaimVerdict

ROOT = Path(__file__).resolve().parents[2]
OCR = json.loads((Path(__file__).parent / "fixtures/ocr.json").read_text(encoding="utf-8"))
PRODUCTS = {p.code: p for p in master.load(ROOT / "data/product_master.csv")}

# Checked by eye against each image.
TRUTH = {
    "A01": ("P1", []),
    "A02": ("P2", ["MRP_MISMATCH"]),
    "A02_v2": ("P2", []),
    "A03": ("P3", ["MISSING_NET_QUANTITY"]),
    "A04": ("P7", ["PROHIBITED_ABSOLUTE_CLAIM", "PROHIBITED_MEDICAL_CLAIM"]),
    "A05": ("P8", ["INGREDIENT_MISSING"]),
    "A06": ("P4", ["MISSING_BATCH_NUMBER", "MISSING_EXPIRY"]),
    "A07": ("P3", ["SPELLING_ERROR"] * 3),
    "A08": ("P6", []),
    "A09": ("P2", ["NET_QUANTITY_WRONG_UNIT"]),
    "A10": ("P5", ["MISSING_CUSTOMER_CARE", "MISSING_LICENCE_NUMBER", "MISSING_MANUFACTURER"]),
    "A11": ("P1", ["MISSING_TAX_INCLUSIVE_TEXT", "MRP_TOO_SMALL"]),
    "A12": ("P8", []),
}


def load(key):
    return [Line(**l) for l in OCR[key]["lines"]], Image.open(ROOT / "data/artworks" / OCR[key]["file"])


def run(key, edit=None, verdicts=None):
    lines, img = load(key)
    if edit:
        lines = edit(lines)
    return rules.evaluate(lines, img, PRODUCTS[TRUTH[key][0]], verdicts)


def types(findings, severity="error"):
    return sorted(f.error_type for f in findings if f.severity == severity)


def swap(old, new):
    def edit(lines):
        assert any(old in l.text for l in lines)
        for l in lines:
            l.text = l.text.replace(old, new)
        return lines
    return edit


@pytest.mark.parametrize("key", TRUTH)
def test_sample_artworks(key):
    findings, _ = run(key)
    assert types(findings) == sorted(TRUTH[key][1])
    assert all(f.rule for f in findings)


@pytest.mark.parametrize("key", TRUTH)
def test_product_is_detected(key):
    assert rules.detect_product(load(key)[0], list(PRODUCTS.values()))[0].code == TRUTH[key][0]


def test_glycerin_inside_a_longer_name_does_not_hide_a_missing_glycerin():
    findings, _ = run("A01", swap("Aqua, Glycerin,", "Aqua,"))
    assert types(findings) == ["INGREDIENT_MISSING"]


def test_lost_comma_is_not_an_error():
    assert types(run("A01", swap("Aqua, Glycerin,", "Aqua Glycerin,"))[0]) == []


def test_swapped_ingredients():
    assert types(run("A01", swap("Aqua, Glycerin,", "Glycerin, Aqua,"))[0]) == ["INGREDIENT_ORDER_WRONG"]


def test_expiry_before_manufacture():
    assert types(run("A01", swap("10/2028", "10/2025"))[0]) == ["EXPIRY_BEFORE_MFG_DATE"]


@pytest.mark.parametrize("text,expected", [
    ("Heals skin", "PROHIBITED_MEDICAL_CLAIM"), ("Permanent glow", "PROHIBITED_ABSOLUTE_CLAIM"),
    ("Keeps skin healthy", "UNAPPROVED_CLAIM"), ("Secure closure", "UNAPPROVED_CLAIM")])
def test_claim_words(text, expected):
    assert expected in types(run("A01", swap("Boosts radiance", text))[0])


def test_ai_can_accept_a_reworded_claim_but_a_person_is_told():
    v = {"Adds radiance": ClaimVerdict(True, "Boosts radiance", "Same benefit.")}
    findings, unknown = run("A01", swap("Boosts radiance", "Adds radiance"), v)
    assert unknown == ["Adds radiance"] and types(findings) == []
    assert types(findings, "warning") == ["CLAIM_REWORDED"]


def test_ai_cannot_override_the_word_ban():
    v = {"Cures dullness": ClaimVerdict(True, "Boosts radiance", "Same.")}
    assert types(run("A01", swap("Boosts radiance", "Cures dullness"), v)[0]) == ["PROHIBITED_MEDICAL_CLAIM"]


def test_wrong_product_selected():
    lines, img = load("A01")
    assert "PRODUCT_NAME_MISMATCH" in types(rules.evaluate(lines, img, PRODUCTS["P4"])[0])


def test_unreadable():
    _, img = load("A01")
    assert types(rules.evaluate([], img, PRODUCTS["P1"])[0]) == ["ARTWORK_UNREADABLE"]
