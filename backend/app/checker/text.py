"""Text comparison helpers."""
import re
from difflib import SequenceMatcher

# Characters the OCR engine mixes up. Folding them means a misread is not
# reported as a spelling mistake on the label.
_FOLD = str.maketrans({"l": "i", "1": "i", "|": "i", "!": "i", "0": "o", "’": "'", "₹": "r"})


def squash(s: str) -> str:
    """Lowercase, letters/digits/%/+ only. OCR often drops spaces."""
    return re.sub(r"[^a-z0-9%+]", "", s.lower())


def fold(s: str) -> str:
    return squash(s.lower().translate(_FOLD))


def same(a: str, b: str) -> bool:
    return fold(a) == fold(b)


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, fold(a), fold(b), autojunk=False).ratio()


def contains(haystack: str, needle: str, threshold: float = 0.86) -> bool:
    """Is `needle` in `haystack`, allowing for a couple of misread letters?"""
    h, n = fold(haystack), fold(needle)
    if n in h:
        return True
    return any(SequenceMatcher(None, h[i:i + len(n)], n, autojunk=False).ratio() >= threshold
               for i in range(max(1, len(h) - len(n) + 1)))
