"""Turns OCR lines into a structured label: sections, labelled fields, claims."""
import re
from dataclasses import dataclass, field

from .ocr import Line
from .text import contains, fold, same, similarity, squash

BRAND = "PILGRIM"

SECTIONS = {
    "DIRECTIONS": ["DIRECTIONS", "DIRECTIONS FOR USE", "HOW TO USE"],
    "INGREDIENTS": ["INGREDIENTS", "FULL INGREDIENTS"],
    "CAUTION": ["CAUTION", "CAUTIONS", "WARNING", "WARNINGS"],
}

# key: (pattern, the label we expect to see, used to spot misspelt labels)
FIELDS = {
    "net_quantity": (r"net\s*(qty|quantity|wt|weight|vol|volume|content)", ["Net Qty", "Net Quantity"]),
    "mrp": (r"\bm\.?\s?r\.?\s?p", []),
    "batch": (r"\bbatch|\blot\s*(no|num)", ["Batch No."]),
    "mfg_date": (r"\b(mfg|mfd|manufactur\w*)\.?\s*(date|on\b)|date of m", ["Mfg. Date"]),
    "expiry": (r"use\s*before|\bexp(iry|ires|\.|\b)|best\s*before|use\s*by", ["Use before", "Expiry"]),
    "manufacturer": (r"\b(manufactured|mfd|mfg)\.?\s*by", ["Manufactured by"]),
    "licence": (r"\blic(en[cs]e|\b|\.)", ["Mfg. Lic. No."]),
    "marketed": (r"marketed|distributed", ["Marketed by"]),
    "care": (r"(customer|consumer)\s*(care|support)|helpline|feedback", ["Customer care"]),
}

QTY = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|mi|m1|litres?|l|gms?|g|kg)\b", re.I)
PANEL_MARK = re.compile(r"^.{0,12}[-–]\s*(front|back)$", re.I)


@dataclass
class Section:
    heading: Line
    expected: str  # correctly spelt heading this one matched
    lines: list[Line] = field(default_factory=list)
    inline: str = ""  # text on the same line as the heading

    @property
    def text(self) -> str:
        return " ".join([self.inline, *(l.text for l in self.lines)]).strip()


@dataclass
class Field:
    lines: list[Line]
    misspelt: str = ""  # expected label, when the printed one is wrong

    @property
    def text(self) -> str:
        return " ".join(l.text for l in self.lines)


@dataclass
class Label:
    lines: list[Line]
    sections: dict[str, Section]
    fields: dict[str, list[Field]]
    front: list[Line]  # lines outside any section or labelled field: name, variant, claims


def _heading(line: Line):
    head, _, rest = line.text.partition(":")
    best = max(((similarity(head, v), key, v) for key, vs in SECTIONS.items() for v in vs))
    return (best[1], best[2], rest.strip()) if best[0] >= 0.82 and len(head) < 30 else None


def _field(line: Line):
    for key, (pattern, _) in FIELDS.items():
        if re.search(pattern, line.text, re.I):
            return key, ""
    label = line.text.partition(":")[0]
    if ":" in line.text:
        score, key, want = max((similarity(label, w), k, w) for k, (_, ws) in FIELDS.items() for w in ws)
        if score >= 0.8:
            return key, want
    return None


def parse(lines: list[Line]) -> Label:
    sections: dict[str, Section] = {}
    fields: dict[str, list[Field]] = {}
    front: list[Line] = []
    current: list[Line] | None = None  # where continuation lines go
    panel = None
    for line in lines:
        if line.panel != panel:
            panel, current = line.panel, None
        if PANEL_MARK.match(line.text):
            continue
        if h := _heading(line):
            key, expected, rest = h
            sections[key] = Section(line, expected, inline=rest)
            current = sections[key].lines
        elif f := _field(line):
            item = Field([line], f[1])
            fields.setdefault(f[0], []).append(item)
            current = item.lines
        elif current is not None:
            current.append(line)
        else:
            front.append(line)  # stray back-panel text lands here too and is checked as a claim
    return Label(lines, sections, fields, front)


def find_name(front: list[Line], name: str) -> tuple[list[Line], float]:
    """The run of 1-3 front lines that best matches the product name."""
    best: tuple[float, list[Line]] = (0.0, [])
    for i in range(len(front)):
        for j in range(i + 1, min(i + 4, len(front) + 1)):
            score = similarity(" ".join(l.text for l in front[i:j]), name)
            if score > best[0]:
                best = (score, front[i:j])
    return best[1], best[0]


def biggest_text(front: list[Line]) -> list[Line]:
    if not front:
        return []
    top = max(l.box[3] for l in front)
    return [l for l in front if l.box[3] >= top * 0.65]


def parse_qty(text: str) -> tuple[float, str] | None:
    m = QTY.search(text)
    if not m:
        return None
    unit = m.group(2).lower()
    unit = {"mi": "ml", "m1": "ml", "gm": "g", "gms": "g", "litre": "l", "litres": "l"}.get(unit, unit)
    return float(m.group(1)), unit


__all__ = ["parse", "find_name", "biggest_text", "parse_qty", "Label", "BRAND",
           "contains", "fold", "same", "similarity", "squash"]
