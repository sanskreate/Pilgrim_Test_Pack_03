"""python -m eval.run_eval [--seed 7] [--rounds 2] [--save DIR]
Precision and recall on generated labels. Errors only; warnings don't count."""
import argparse
from collections import Counter
from pathlib import Path

from app.checker import master, ocr, rules
from eval.make_labels import generate

DATA = Path(__file__).resolve().parents[2] / "data"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--seed", type=int, default=7)
    a.add_argument("--rounds", type=int, default=2)
    a.add_argument("--save")
    a = a.parse_args()
    tp = fp = fn = labels = exact = 0
    for name, p, img, want in generate(master.load(DATA / "product_master.csv"), a.seed, a.rounds):
        lines = ocr.read(img)
        found = [f for f in rules.evaluate(lines, img, p)[0] if f.severity == "error"]
        w, g = Counter(want), Counter(f.error_type for f in found)
        hit = sum((w & g).values())
        tp, fp, fn = tp + hit, fp + sum(g.values()) - hit, fn + sum(w.values()) - hit
        labels, exact = labels + 1, exact + (w == g)
        if w != g:
            print(f"{name} ({p.code}) wanted {dict(w)}")
            for f in found:
                print("    got", f.error_type, "|", f.detail)
            if a.save:
                Path(a.save).mkdir(parents=True, exist_ok=True)
                img.save(Path(a.save) / f"{name}.png")
    print(f"labels {labels}  fully correct {exact}  caught {tp}/{tp + fn}  false alarms {fp}")
    print(f"recall {tp / max(1, tp + fn):.3f}  precision {tp / max(1, tp + fp):.3f}")


if __name__ == "__main__":
    main()
