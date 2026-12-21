"""Saves OCR output for the sample artworks so the rule tests run in seconds."""
import json
from pathlib import Path

from PIL import Image

from app.checker import ocr

ROOT = Path(__file__).resolve().parents[2]
out = {}
for f in sorted((ROOT / "data/artworks").glob("*.png")):
    key = "A02_v2" if "_v2" in f.name else f.name[:3]
    out[key] = {"file": f.name, "lines": [l.dict() for l in ocr.read(Image.open(f))]}
(Path(__file__).parent / "fixtures/ocr.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
