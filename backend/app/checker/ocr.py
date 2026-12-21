"""Reads the label exactly as printed. No language model here: an LLM tends to
"fix" typos, and typos are one of the things we have to catch."""
import os
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

TARGET_LONG_SIDE = 1900  # RapidOCR shrinks anything above 2000px
RECHECK_BELOW = 0.95

_engine = None
_lock = threading.Lock()


@dataclass
class Line:
    text: str
    score: float
    panel: str  # front | back | full
    box: list[int]  # x, y, w, h in original image pixels

    def dict(self):
        return asdict(self)


def cpu_limit() -> int:
    """CPUs this container may use. os.cpu_count() reports the whole host, which
    makes the OCR engine start far too many threads and get throttled."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        return max(1, int(quota) // int(period))
    except (OSError, ValueError):  # not in a container, or no limit ("max")
        return os.cpu_count() or 1


def engine():
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR
        # Measured in a 2-CPU container: 32s -> 4.6s per label from the thread
        # limit, 1.2 GB -> 0.5 GB from turning the memory arena off.
        threads = cpu_limit()
        cv2.setNumThreads(threads)
        _engine = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": threads,
                                   "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                                   "EngineConfig.onnxruntime.enable_cpu_mem_arena": False})
    return _engine


def split_panels(img: np.ndarray) -> list[tuple[str, int, int]]:
    """Front and back sit side by side with a plain gutter between them.
    Find the widest plain column band in the middle third; no band = one panel."""
    h, w = img.shape[:2]
    plain = (img.max(axis=0).astype(int) - img.min(axis=0)).max(axis=1) < 12
    best, start = (0, 0), None
    for x in range(w // 3, 2 * w // 3 + 1):
        if plain[x] and start is None:
            start = x
        elif not plain[x] and start is not None:
            best, start = max(best, (x - start, start)), None
    width, left = best
    if width < w * 0.01:
        return [("full", 0, w)]
    mid = left + width // 2
    return [("front", 0, mid), ("back", mid, w)]


def _tidy(text: str) -> str:
    return re.sub(r"%(?=[A-Za-z])", "% ", text).strip()  # OCR drops the space in "100% guaranteed"


def _zoom_read(img: np.ndarray, box: list[int]) -> tuple[str, float]:
    x, y, w, h = box
    pad = max(2, h // 5)
    crop = img[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
    scale = 64 / max(1, crop.shape[0])
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    r = engine()(crop, use_det=False, use_cls=False, use_rec=True)
    return (r.txts[0], float(r.scores[0])) if r.txts else ("", 0.0)


def read(image: Image.Image) -> list[Line]:
    rgb = np.array(image.convert("RGB"))
    bgr = rgb[:, :, ::-1].copy()
    lines: list[Line] = []
    with _lock:  # one OCR at a time keeps memory flat on a small host
        for panel, x0, x1 in split_panels(bgr):
            part = bgr[:, x0:x1]
            scale = min(4.0, TARGET_LONG_SIDE / max(part.shape[:2]))
            interp = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
            # RapidOCR keeps these flags between calls, so always pass all three.
            r = engine()(cv2.resize(part, None, fx=scale, fy=scale, interpolation=interp),
                         use_det=True, use_cls=False, use_rec=True)
            if r.boxes is None:
                continue
            for quad, text, score in zip(r.boxes, r.txts, r.scores):
                xs, ys = quad[:, 0] / scale, quad[:, 1] / scale
                box = [int(xs.min()) + x0, int(ys.min()),
                       int(np.ceil(xs.max() - xs.min())), int(np.ceil(ys.max() - ys.min()))]
                line = Line(_tidy(text), float(score), panel, box)
                if line.score < RECHECK_BELOW:
                    text2, score2 = _zoom_read(bgr, box)
                    if score2 > line.score:
                        line.text, line.score = _tidy(text2), score2
                lines.append(line)
    lines.sort(key=lambda l: (l.panel != "front", l.box[1], l.box[0]))
    return lines


def ink_height(image: Image.Image, box: list[int], portion: float = 1.0) -> float:
    """Height of the tall letters in a line, in pixels.
    OCR boxes include padding, so they can't be used to compare print sizes.
    `portion` keeps only the left part of the line (e.g. before "(Inclusive...")."""
    x, y, w, h = box
    gray = np.array(image.convert("L"))[max(0, y - 1):y + h + 1, x:x + max(1, int(w * portion))]
    if gray.size == 0:
        return 0.0
    up = 4
    gray = cv2.resize(gray, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if ink.mean() > 127:  # light text on dark background
        ink = 255 - ink
    n, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    heights = [s[cv2.CC_STAT_HEIGHT] for s in stats[1:n] if s[cv2.CC_STAT_AREA] > up * up]
    if not heights:
        return 0.0
    tallest = max(heights)
    letters = [v for v in heights if v > tallest * 0.45]  # drop dots and commas
    return float(np.percentile(letters, 80)) / up
