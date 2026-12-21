"""Draws labels like the sample packs, plants known errors, and records the answer.
Used to measure the checker on artwork it was not written against."""
import random
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIRS = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/liberation")]
FONTS = {"sans": ["arial.ttf", "LiberationSans-Regular.ttf"], "bold": ["arialbd.ttf", "LiberationSans-Bold.ttf"],
         "serif": ["georgia.ttf", "LiberationSerif-Regular.ttf"]}


def font(kind, size):
    for d in FONT_DIRS:
        for name in FONTS[kind]:
            if (d / name).exists():
                return ImageFont.truetype(str(d / name), size)
    raise FileNotFoundError("No usable font found")


def typo(word, rng):
    """Drop, double or swap a letter. Skips i/l/1, which OCR can't tell apart."""
    spots = [i for i in range(1, len(word) - 1) if word[i].isalpha() and word[i] not in "ilI" and word[i] != word[i + 1]]
    i = rng.choice(spots)
    kind = rng.choice(["drop", "double", "swap"])
    if kind == "drop":
        return word[:i] + word[i + 1:]
    if kind == "double":
        return word[:i] + word[i] * 2 + word[i + 1:]
    return word[:i] + word[i + 1] + word[i] + word[i + 2:]


def spec_for(p):
    return dict(name=p.name, variant=p.variant, claims=list(p.approved_claims), qty_front=p.net_quantity,
                qty_back=p.net_quantity, mrp=f"MRP Rs {p.mrp:.2f}", tax="(Inclusive of all taxes)",
                batch="Batch No.: PGB2611A", mfg="Mfg. Date: 11/2026", exp="Use before: 10/2028",
                ingredients=list(p.ingredients), heads=["DIRECTIONS", "INGREDIENTS", "CAUTION"],
                maker="Manufactured by: Sunline Cosmetics Pvt. Ltd., Plot 14, MIDC Phase 2, Taloja, Raigad 410208, Maharashtra",
                lic="Mfg. Lic. No.: MH/COS/2024/1187", care="Customer care: care@example.com | 1800-000-0000 (Mon-Sat, 10am-6pm)",
                mrp_size=15, qty_size=13, ing_size=13)


def mutate(kind, s, p, rng):
    """Applies one planted error and returns the error types the checker should report."""
    num, unit = p.net_quantity.split()
    if kind == "clean":
        return []
    if kind == "rupee_sign":
        s["mrp"] = f"MRP \u20b9{p.mrp:.0f}"
        return []
    if kind == "long_dates":
        s["mfg"], s["exp"] = "Mfg. Date: Nov 2026", "Expiry: Oct 2028"
        return []
    if kind == "mrp_wrong":
        s["mrp"] = f"MRP Rs {p.mrp + rng.choice([-50, 50, 100]):.2f}"
        return ["MRP_MISMATCH"]
    if kind == "qty_wrong":
        s["qty_back"] = f"{int(num) * 2} {unit}"
        return ["NET_QUANTITY_MISMATCH"]
    if kind == "unit_wrong":
        s["qty_back"] = s["qty_front"] = f"{num} {'g' if unit == 'ml' else 'ml'}"
        return ["NET_QUANTITY_WRONG_UNIT"]
    if kind == "name_typo":
        w = s["name"].split()
        i = rng.choice([i for i, x in enumerate(w) if len(x) > 4])
        w[i] = typo(w[i], rng)
        s["name"] = " ".join(w)
        return ["SPELLING_ERROR"]
    if kind == "ing_typo":
        i = rng.choice([i for i, x in enumerate(s["ingredients"]) if len(x) > 7])
        s["ingredients"][i] = typo(s["ingredients"][i], rng)
        return ["SPELLING_ERROR"]
    if kind == "head_typo":
        i = rng.randrange(3)
        s["heads"][i] = typo(s["heads"][i], rng)
        return ["SPELLING_ERROR"]
    if kind == "ing_missing":
        s["ingredients"].pop(rng.randrange(1, len(s["ingredients"])))
        return ["INGREDIENT_MISSING"]
    if kind == "ing_order":
        i = rng.randrange(1, len(s["ingredients"]) - 1)
        s["ingredients"][i:i + 2] = s["ingredients"][i:i + 2][::-1]
        return ["INGREDIENT_ORDER_WRONG"]
    if kind == "ing_extra":
        s["ingredients"].insert(2, "Parfum")
        return ["INGREDIENT_NOT_IN_MASTER"]
    if kind == "medical":
        s["claims"].append(rng.choice(["Treats acne fast", "Heals damaged skin", "Prevents dandruff", "Clinically proven results"]))
        return ["PROHIBITED_MEDICAL_CLAIM"]
    if kind == "absolute":
        s["claims"].append(rng.choice(["Permanent glow", "Miracle formula", "Instant results", "Guaranteed softness"]))
        return ["PROHIBITED_ABSOLUTE_CLAIM"]
    if kind == "unapproved":
        s["claims"].append(rng.choice(["Dermatologist recommended", "Removes dark spots", "Vegan and cruelty free"]))
        return ["UNAPPROVED_CLAIM"]
    if kind == "mrp_small":
        s["mrp_size"] = 9
        return ["MRP_TOO_SMALL"]
    if kind == "qty_small":
        s["qty_size"] = 9
        return ["NET_QUANTITY_TOO_SMALL"]
    if kind == "no_pin":
        s["maker"] = s["maker"].replace(" 410208", "")
        return ["MANUFACTURER_ADDRESS_INCOMPLETE"]
    if kind == "exp_early":
        s["exp"] = "Use before: 10/2025"
        return ["EXPIRY_BEFORE_MFG_DATE"]
    missing = {"no_tax": ("tax", "MISSING_TAX_INCLUSIVE_TEXT"), "no_batch": ("batch", "MISSING_BATCH_NUMBER"),
               "no_mfg": ("mfg", "MISSING_MFG_DATE"), "no_exp": ("exp", "MISSING_EXPIRY"),
               "no_maker": ("maker", "MISSING_MANUFACTURER"), "no_lic": ("lic", "MISSING_LICENCE_NUMBER"),
               "no_care": ("care", "MISSING_CUSTOMER_CARE")}
    key, code = missing[kind]
    s[key] = ""
    return [code]


KINDS = ["clean", "clean", "rupee_sign", "long_dates", "mrp_wrong", "qty_wrong", "unit_wrong", "name_typo", "name_typo",
         "ing_typo", "ing_typo", "ing_typo", "head_typo", "ing_missing", "ing_order", "ing_extra", "medical", "absolute",
         "unapproved", "mrp_small", "qty_small", "no_pin", "exp_early", "no_tax", "no_batch", "no_mfg", "no_exp",
         "no_maker", "no_lic", "no_care"]


def draw(s, scale=1.0):
    k = lambda v: int(round(v * scale))
    img = Image.new("RGB", (k(1204), k(956)), "#e8e5e0")
    d = ImageDraw.Draw(img)
    for x in (28, 616):
        d.rectangle([k(x), k(28), k(x + 560), k(928)], fill="#fbf8f3", outline="#999999", width=k(2))

    def wrap(text, f, width):
        rows, row = [], ""
        for w in text.split():
            if row and d.textlength(f"{row} {w}", font=f) > width:
                rows.append(row)
                row = w
            else:
                row = f"{row} {w}".strip()
        return rows + [row]

    def put(x, y, text, kind, size, gap=1.45, width=476):
        f = font(kind, k(size))
        for row in wrap(text, f, k(width)):
            d.text((k(x), k(y)), row, font=f, fill="#222222")
            y += size * gap
        return y

    put(70, 72, "PILGRIM", "bold", 22)
    y = put(70, 215, s["name"], "serif", 42, 1.15)
    y = put(70, y + 6, s["variant"], "sans", 18) + 30
    for c in s["claims"]:
        d.ellipse([k(73), k(y + 8), k(78), k(y + 13)], fill="#222222")
        y = put(90, y, c, "sans", 17) + 5
    put(70, 862, s["qty_front"], "sans", 20)

    y = put(658, 86, s["heads"][0], "bold", 13) + 5
    y = put(658, y, "Apply on clean skin or scalp. Use daily. For external use only.", "sans", 13) + 13
    y = put(658, y, s["heads"][1], "bold", 13) + 5
    y = put(658, y, ", ".join(s["ingredients"]) + ".", "sans", s["ing_size"]) + 13
    y = put(658, y, s["heads"][2], "bold", 13) + 5
    y = put(658, y, "Do a patch test before use. Avoid contact with eyes. Keep out of reach of children.", "sans", 13) + 28
    if s["qty_back"]:
        y = put(671, y, f"Net Qty: {s['qty_back']}", "sans", s["qty_size"], 1.5)
    f = font("bold", k(s["mrp_size"]))
    d.text((k(671), k(y)), s["mrp"], font=f, fill="#222222")
    if s["tax"]:
        d.text((k(671) + d.textlength(s["mrp"] + " ", font=f), k(y + s["mrp_size"] - 11)), s["tax"], font=font("sans", k(10)), fill="#222222")
    y += 22
    for key in ("batch", "mfg", "exp"):
        if s[key]:
            y = put(671, y, s[key], "sans", 13, 1.5)
    y += 18
    for key in ("maker", "lic"):
        if s[key]:
            y = put(658, y, s[key], "sans", 10, 1.5)
    y = put(658, y + 8, "Marketed by: Pilgrim (mock), 5th Floor, Sample Business Park, Andheri East, Mumbai 400069", "sans", 10, 1.5)
    if s["care"]:
        put(658, y + 8, s["care"], "sans", 10, 1.5)
    return img


def generate(products, seed, rounds=2):
    rng = random.Random(seed)
    for n in range(rounds):
        for i, kind in enumerate(KINDS):
            p = replace(products[rng.randrange(len(products))])
            s = spec_for(p)
            expected = mutate(kind, s, p, rng)
            yield f"S{n}{i:02d}_{kind}", p, draw(s, rng.choice([1.0, 1.0, 1.5])), expected
