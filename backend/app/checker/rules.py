"""The rule engine. Every finding names the rule in rules.md it comes from.

Severity:
  error   - blocks approval until fixed or dismissed by a reviewer with a reason
  warning - a person should look, but it doesn't block
"""
import re
from dataclasses import asdict, dataclass

from PIL import Image

from .ocr import Line, ink_height
from .parse import BRAND, QTY, Label, biggest_text, find_name, parse, parse_qty
from .text import _FOLD, contains, fold, same, similarity, squash

SIZE_TOLERANCE = 0.90  # allows for anti-aliasing when comparing print sizes


@dataclass
class Finding:
    error_type: str
    rule: str
    detail: str
    severity: str = "error"
    box: list[int] | None = None
    source: str = "rules"

    def dict(self):
        return asdict(self)


@dataclass
class Product:
    code: str
    name: str
    variant: str
    net_quantity: str
    mrp: float
    ingredients: list[str]
    approved_claims: list[str]


@dataclass
class ClaimVerdict:
    """The AI's opinion on a claim that isn't word-for-word on the approved list."""
    same_meaning: bool
    matches: str
    reason: str


# --- prohibited words (rules 3.2 and 3.3) -----------------------------------
def _loose(s: str) -> str:
    return s.lower().translate(_FOLD)


MEDICAL = {r"cur(?:e|es|ed|ing)": "cure", r"treat(?:s|ed|ing|ment|ments)?": "treat",
           r"heal(?:s|ed|ing)?": "heal", r"prevent(?:s|ed|ing|ion|ive)?": "prevent",
           r"diseases?": "disease", r"medicines?|medicinal|medicated": "medicine",
           r"clinically\s*proven": "clinically proven"}
ABSOLUTE = {r"100\s*%": "100%", r"guarantee(?:s|d)?": "guaranteed", r"permanent(?:ly)?": "permanent",
            r"instant\s*results?": "instant results", r"miracles?|miraculous": "miracle"}


def _fold_pattern(p: str) -> str:
    # fold the letters but leave regex escapes such as \s alone
    return re.sub(r"\\.|[a-z0-9]", lambda m: m.group() if m.group()[0] == "\\" else _loose(m.group()), p)


def _compile(words):
    return [(re.compile(r"(?<![a-z0-9])(?:%s)" % _fold_pattern(p) + ("" if p.endswith("%") else "(?![a-z])")), w) for p, w in words.items()]


_MEDICAL, _ABSOLUTE = _compile(MEDICAL), _compile(ABSOLUTE)


def prohibited(text: str, approved: list[str]) -> tuple[list[str], list[str]]:
    t = _loose(text)
    approved_text = " ".join(_loose(a) for a in approved)
    med = [w for p, w in _MEDICAL if p.search(t) and not (w == "clinically proven" and p.search(approved_text))]
    return med, [w for p, w in _ABSOLUTE if p.search(t)]


# --- helpers ----------------------------------------------------------------
def _union(lines: list[Line]) -> list[int] | None:
    if not lines:
        return None
    x0, y0 = min(l.box[0] for l in lines), min(l.box[1] for l in lines)
    x1, y1 = max(l.box[0] + l.box[2] for l in lines), max(l.box[1] + l.box[3] for l in lines)
    return [x0, y0, x1 - x0, y1 - y0]


def _text(lines: list[Line]) -> str:
    return " ".join(l.text for l in lines)


MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def parse_month(text: str) -> tuple[int, int] | None:
    """(year, month) from 11/2026, 11-26, Nov 2026 and similar."""
    if m := re.search(r"(?<!\d)(0?[1-9]|1[0-2])\s*[/.\-]\s*(20\d\d|\d\d)(?!\d)", text):
        year = int(m.group(2))
        return (year if year > 100 else 2000 + year), int(m.group(1))
    if m := re.search(r"\b(%s)[a-z]*\.?[\s\-/,]*(20\d\d|\d\d)\b" % "|".join(MONTHS), text, re.I):
        year = int(m.group(2))
        return (year if year > 100 else 2000 + year), MONTHS.index(m.group(1).lower()) + 1
    return None


# --- individual checks ------------------------------------------------------
def check_name(label: Label, p: Product, used: list[Line]) -> list[Finding]:
    lines, score = find_name(label.front, p.name)
    if score < 0.6:
        lines = [l for l in biggest_text(label.front) if not same(l.text, BRAND)]
        used += lines
        if not lines:
            return [Finding("MISSING_PRODUCT_NAME", "1.1", f'Product name "{p.name}" was not found on the pack.')]
        return [Finding("PRODUCT_NAME_MISMATCH", "1.1",
                        f'Pack says "{_text(lines)}" but the product master says "{p.name}".', box=_union(lines))]
    used += lines
    printed = _text(lines)
    if same(printed, p.name):
        return []
    want, got = p.name.split(), printed.split()
    wrong = [(g, w) for g, w in zip(got, want) if not same(g, w)]
    if len(want) == len(got) and wrong and all(similarity(g, w) >= 0.75 for g, w in wrong):
        return [Finding("SPELLING_ERROR", "2.2", f'Product name: "{g}" should be "{w}".', box=_union(lines))
                for g, w in wrong]
    return [Finding("PRODUCT_NAME_MISMATCH", "1.1",
                    f'Pack says "{printed}" but the product master says "{p.name}".', box=_union(lines))]


def check_variant(label: Label, p: Product, used: list[Line]) -> list[Finding]:
    if not p.variant:
        return []
    rest = [l for l in label.front if l not in used]
    for l in rest:
        if same(l.text, p.variant):
            used.append(l)
            return []
    below = [l for l in rest if used and l.panel == used[0].panel and l.box[1] > used[-1].box[1]]
    if below and not any(same(below[0].text, c) for c in p.approved_claims):
        l = below[0]
        if similarity(l.text, p.variant) >= 0.5 and not any(prohibited(l.text, p.approved_claims)):
            used.append(l)
            return [Finding("VARIANT_MISMATCH", "1.1",
                            f'Pack says "{l.text}" but the product master says "{p.variant}".', box=l.box)]
    return [Finding("VARIANT_NOT_FOUND", "1.1", f'Variant line "{p.variant}" was not found under the product name.',
                    severity="warning")]


def check_quantity(label: Label, p: Product, used: list[Line]) -> tuple[list[Finding], list[tuple[Line, str]]]:
    seen: list[tuple[Line, str]] = []
    for f in label.fields.get("net_quantity", []):
        for l in f.lines:
            if parse_qty(l.text):
                seen.append((l, "back" if l.panel == "back" else "front"))
                break
    for l in label.front:
        m = QTY.search(l.text)
        if m and squash(m.group()) == squash(l.text):  # a line that is only a quantity
            seen.append((l, l.panel))
            used.append(l)
    if not seen:
        return [Finding("MISSING_NET_QUANTITY", "1.2",
                        f"Net quantity is not on the front or back. It should be {p.net_quantity}.")], []
    want = parse_qty(p.net_quantity)
    wrong: dict[tuple, list] = {}
    for l, side in seen:
        if (got := parse_qty(l.text)) != want:
            wrong.setdefault(got, []).append((l, side))
    out = []
    for (num, unit), where in wrong.items():
        sides = " and ".join(sorted({s for _, s in where}))
        kind = "NET_QUANTITY_WRONG_UNIT" if num == want[0] else "NET_QUANTITY_MISMATCH"
        out.append(Finding(kind, "1.2", f"Net quantity on the {sides} is {num:g} {unit}, "
                           f"but the product master says {p.net_quantity}.", box=where[-1][0].box))
    return out, seen


PRICE = re.compile(r"m\.?\s?r\.?\s?p\.?:?\s*([^\d(]*?)\s*(\d[\d,]*(?:\.\d{1,2})?)", re.I)


def check_mrp(label: Label, p: Product) -> tuple[list[Finding], Line | None]:
    out: list[Finding] = []
    mrp_line = None
    for f in label.fields.get("mrp", []):
        m = PRICE.search(f.text)
        if not m:
            continue
        mrp_line = mrp_line or f.lines[0]
        currency, price = m.group(1).strip(), float(m.group(2).replace(",", ""))
        if abs(price - p.mrp) > 0.001:
            # With no currency seen, a leading extra digit is usually the ₹ sign misread.
            if not currency and m.group(2).replace(",", "")[1:].split(".")[0] == f"{p.mrp:g}":
                out.append(Finding("MRP_HARD_TO_READ", "1.3", f'Read as "{f.lines[0].text}". The ₹ sign may have been '
                                   f"misread; confirm the MRP is Rs {p.mrp:g}.", "warning", f.lines[0].box))
            else:
                out.append(Finding("MRP_MISMATCH", "1.3", f"MRP on the pack is Rs {price:g}, but the product "
                                   f"master says Rs {p.mrp:g}.", box=f.lines[0].box))
    if not mrp_line:
        out.append(Finding("MISSING_MRP", "1.3", f'No MRP found. It should read "MRP Rs {p.mrp:g}".'))
    near = [l for l in label.lines if mrp_line is None or
            (l.panel == mrp_line.panel and abs(l.box[1] - mrp_line.box[1]) < 60)]
    phrases = ("inclusive of all taxes", "incl. of all taxes")
    if not any(contains(_text(near), ph) for ph in phrases):
        elsewhere = any(contains(_text(label.lines), ph) for ph in phrases)
        out.append(Finding("MISSING_TAX_INCLUSIVE_TEXT", "1.4",
                           '"Inclusive of all taxes" is on the pack but not next to the MRP.' if elsewhere else
                           '"Inclusive of all taxes" is missing next to the MRP.',
                           box=mrp_line.box if mrp_line else None))
    return out, mrp_line


def check_batch_and_dates(label: Label) -> list[Finding]:
    out = []
    batch = label.fields.get("batch")
    if not batch:
        out.append(Finding("MISSING_BATCH_NUMBER", "1.5", 'No "Batch No." on the pack.'))
    else:
        value = re.sub(r"(?i)^.*?(batch|lot)\s*(number|num|no)?\s*[.:]*\s*", "", batch[0].text)
        if not re.search(r"[A-Za-z0-9]{2,}", value):
            out.append(Finding("MISSING_BATCH_NUMBER", "1.5", '"Batch No." is printed but has no number after it.',
                               box=batch[0].lines[0].box))
    dates = {}
    for key, rule, missing, name in (("mfg_date", "1.6", "MISSING_MFG_DATE", "Manufacturing date"),
                                     ("expiry", "1.7", "MISSING_EXPIRY", "Expiry / use before date")):
        f = label.fields.get(key)
        if not f:
            out.append(Finding(missing, rule, f"{name} is missing."))
        elif not (d := parse_month(f[0].text)):
            out.append(Finding(missing, rule, f'{name} has no valid month and year: "{f[0].text}".',
                               box=f[0].lines[0].box))
        else:
            dates[key] = d
    if len(dates) == 2 and dates["expiry"] <= dates["mfg_date"]:
        out.append(Finding("EXPIRY_BEFORE_MFG_DATE", "1.7", "The expiry date is not after the manufacturing date.",
                           box=label.fields["expiry"][0].lines[0].box))
    return out


def check_maker(label: Label) -> list[Finding]:
    out = []
    maker = label.fields.get("manufacturer")
    if not maker:
        extra = ' "Marketed by" is a different declaration and does not count.' if "marketed" in label.fields else ""
        out.append(Finding("MISSING_MANUFACTURER", "1.8", "Manufacturer name and address are missing." + extra))
    else:
        address = re.sub(r"(?i)^.*?\bby\b\s*:?\s*", "", maker[0].text)
        if not re.search(r"(?<!\d)[1-9]\d{2}\s?\d{3}(?!\d)", address):
            out.append(Finding("MANUFACTURER_ADDRESS_INCOMPLETE", "1.8", "Manufacturer address has no PIN code.",
                               box=_union(maker[0].lines)))
        elif address.count(",") < 2:
            out.append(Finding("MANUFACTURER_ADDRESS_INCOMPLETE", "1.8", "Manufacturer address does not look complete.",
                               box=_union(maker[0].lines)))
    lic = label.fields.get("licence")
    if not lic:
        out.append(Finding("MISSING_LICENCE_NUMBER", "1.9", "Manufacturing licence number is missing."))
    elif not re.search(r"\d{2,}", lic[0].text):
        out.append(Finding("MISSING_LICENCE_NUMBER", "1.9", "Licence label is printed but has no number after it.",
                           box=lic[0].lines[0].box))
    care = " ".join(f.text for f in label.fields.get("care", []))
    email = re.search(r"\S+@\S+\.\w+", _text(label.lines))
    phone = re.search(r"\+?\d[\d\s\-]{7,}\d", care)
    if not email and not phone:
        out.append(Finding("MISSING_CUSTOMER_CARE", "1.10", "No customer care email or phone number."))
    elif not (email and phone):
        out.append(Finding("CUSTOMER_CARE_PARTIAL", "1.10", f"Only {'an email' if email else 'a phone number'} is "
                           "given for customer care. Both are preferred.", "warning"))
    return out


def check_ingredients(label: Label, p: Product) -> list[Finding]:
    sec = label.sections.get("INGREDIENTS")
    if not sec or not sec.text:
        return [Finding("MISSING_INGREDIENT_LIST", "1.11", "The ingredient list is missing.")]
    box = _union(sec.lines) or sec.heading.box
    tokens = [t.strip() for t in re.split(r"[,;](?!\d)|\.(?=\s|$)", sec.text) if squash(t)]
    left = dict(enumerate(tokens))
    position: dict[str, float] = {}
    out: list[Finding] = []

    def take(accept):
        for ing in p.ingredients:
            if ing not in position and left:
                i = accept(ing)
                if i is not None:
                    yield ing, i

    for ing, i in take(lambda g: next((i for i, t in left.items() if same(t, g)), None)):
        position[ing] = i
        left.pop(i)
    # A lost comma glues two ingredients together. Only search leftovers, because
    # "Glycerin" is also inside "Ethylhexylglycerin".
    glued: dict[int, str] = {}
    for ing, i in take(lambda g: next((i for i, t in left.items() if fold(g) in fold(t)), None)):
        rest = glued.get(i, fold(left[i]))
        position[ing] = i + rest.find(fold(ing)) / 1000
        glued[i] = rest.replace(fold(ing), "", 1)
    for i, rest in glued.items():
        left.pop(i) if len(rest) < 3 else left.update({i: rest})
    for ing in p.ingredients:
        if ing in position or not left:
            continue
        score, i = max((similarity(t, ing), i) for i, t in left.items())
        if score >= 0.8:
            out.append(Finding("SPELLING_ERROR", "2.2", f'Ingredient: "{left[i]}" should be "{ing}".', box=box))
            position[ing] = i
            left.pop(i)
    for ing in p.ingredients:
        if ing not in position:
            out.append(Finding("INGREDIENT_MISSING", "1.11", f'"{ing}" is in the product master but not on the pack.',
                               box=box))
    for t in left.values():
        out.append(Finding("INGREDIENT_NOT_IN_MASTER", "1.11", f'"{t}" is on the pack but not in the product master.',
                           box=box))
    order = [position[i] for i in p.ingredients if i in position]
    if order != sorted(order):
        printed = ", ".join(sorted(position, key=position.get))
        out.append(Finding("INGREDIENT_ORDER_WRONG", "1.11", "Ingredients are not in the product master's order. "
                           f"Pack order: {printed}.", box=box))
    return out


def check_headings(label: Label) -> list[Finding]:
    out = []
    for key, name in (("DIRECTIONS", "Directions for use"), ("CAUTION", "Cautions")):
        sec = label.sections.get(key)
        if not sec or not sec.text:
            out.append(Finding(f"MISSING_{key}", "1.12", f"{name} are missing."))
    for sec in label.sections.values():
        head = sec.heading.text.partition(":")[0].strip()
        if not same(head, sec.expected):
            out.append(Finding("SPELLING_ERROR", "2.2", f'Heading: "{head}" should be "{sec.expected}".',
                               box=sec.heading.box))
    for fields in label.fields.values():
        for f in fields:
            if f.misspelt:
                head = f.lines[0].text.partition(":")[0].strip()
                out.append(Finding("SPELLING_ERROR", "2.2", f'Heading: "{head}" should be "{f.misspelt}".',
                                   box=f.lines[0].box))
    return out


def check_sizes(label: Label, image: Image.Image, mrp: Line | None, quantities) -> list[Finding]:
    sec = label.sections.get("INGREDIENTS")
    if not sec or not sec.lines:
        return []
    heights = sorted(ink_height(image, l.box) for l in sec.lines)
    base = heights[len(heights) // 2]
    if not base:
        return []
    out = []
    items = [(mrp, "MRP", "MRP_TOO_SMALL")] if mrp else []
    items += [(l, f"Net quantity on the {side}", "NET_QUANTITY_TOO_SMALL") for l, side in quantities]
    for l, what, kind in items:
        before_bracket = l.text.split("(")[0]
        size = ink_height(image, l.box, max(0.15, len(before_bracket) / max(1, len(l.text)) * 0.95))
        if size and size < base * SIZE_TOLERANCE:
            out.append(Finding(kind, "2.1", f"{what} text is about {size:.0f}px tall; the ingredient list is about "
                               f"{base:.0f}px. It must be at least as large.", box=l.box))
    return out


def claim_lines(label: Label, p: Product, used: list[Line]) -> list[tuple[str, list[Line]]]:
    """Text left over once the known items are accounted for. Anything the
    product master doesn't explain is treated as a claim."""
    rest = [l for l in label.front if l not in used and not same(l.text, BRAND) and len(squash(l.text)) > 2]
    groups: list[list[Line]] = []
    for l in rest:
        # A line starting in lowercase continues the claim above it.
        if groups and l.text[:1].islower() and groups[-1][-1].panel == l.panel:
            groups[-1].append(l)
        else:
            groups.append([l])
    out = []
    for g in groups:
        text = re.sub(r"^[^\w₹%+]+", "", _text(g))
        out.append((text, g))
    return out


def approved(text: str, p: Product) -> bool:
    return any(same(text, c) for c in [*p.approved_claims, p.name, p.variant])


def check_claims(label: Label, p: Product, used: list[Line], verdicts: dict[str, ClaimVerdict] | None
                 ) -> tuple[list[Finding], list[str]]:
    out: list[Finding] = []
    unknown: list[str] = []
    done: list[Line] = []

    def flag_words(text, lines) -> bool:
        med, abso = prohibited(text, p.approved_claims)
        if not med and not abso:
            return False
        parts = ([f'medical wording ({", ".join(med)})'] if med else []) + \
                ([f'absolute wording ({", ".join(abso)})'] if abso else [])
        out.append(Finding("PROHIBITED_MEDICAL_CLAIM" if med else "PROHIBITED_ABSOLUTE_CLAIM",
                           "3.2" if med else "3.3", f'"{text}" uses {" and ".join(parts)}, which is never allowed.',
                           box=_union(lines)))
        return True

    for text, lines in claim_lines(label, p, used):
        done += lines
        # The word ban comes first and never depends on the AI.
        if approved(text, p) or flag_words(text, lines):
            continue
        near = max(p.approved_claims, key=lambda c: similarity(text, c), default="")
        if near and similarity(text, near) >= 0.9:
            out.append(Finding("CLAIM_WORDING_CHECK", "3.1", f'"{text}" is almost the approved claim "{near}". '
                               "Check for a typo.", "warning", _union(lines)))
            continue
        unknown.append(text)
        v = (verdicts or {}).get(text)
        if v and v.same_meaning:
            out.append(Finding("CLAIM_REWORDED", "3.1", f'"{text}" is not word-for-word approved. The AI judged it the '
                               f'same as "{v.matches}": {v.reason}', "warning", _union(lines), "ai"))
        else:
            why = f" {v.reason}" if v else " No AI opinion was available, so a person should judge the wording."
            out.append(Finding("UNAPPROVED_CLAIM", "3.1", f'"{text}" is not on the approved claims list.{why}',
                               box=_union(lines), source="ai" if v else "rules"))
    skip = {id(l) for f in label.fields.get("manufacturer", []) + label.fields.get("marketed", []) for l in f.lines}
    for l in label.lines:
        if l not in done and id(l) not in skip and not approved(l.text, p):
            flag_words(l.text, [l])
    return out, unknown


def evaluate(lines: list[Line], image: Image.Image, p: Product,
             verdicts: dict[str, ClaimVerdict] | None = None) -> tuple[list[Finding], list[str]]:
    """Returns the findings and the claims that need a judgement on meaning."""
    if len(lines) < 5:
        return [Finding("ARTWORK_UNREADABLE", "2.1", "Almost no text could be read. Upload a sharper image.")], []
    label = parse(lines)
    used: list[Line] = []
    out = check_name(label, p, used)
    out += check_variant(label, p, used)
    qty, quantities = check_quantity(label, p, used)
    mrp, mrp_line = check_mrp(label, p)
    claims, unknown = check_claims(label, p, used, verdicts)
    out += qty + mrp + check_batch_and_dates(label) + check_maker(label) + check_ingredients(label, p)
    out += check_headings(label) + check_sizes(label, image, mrp_line, quantities) + claims
    return out, unknown


def detect_product(lines: list[Line], products: list[Product]) -> tuple[Product, float]:
    label = parse(lines)
    return max(((p, find_name(label.front, p.name)[1]) for p in products), key=lambda x: x[1])
