"""python -m app.export  ->  writes output/check_results.csv for A01-A12.
Runs the same check as the web app, straight from the image files."""
import sys

from .checker import master
from .config import ROOT, settings
from .reports import report_rows, to_csv
from .seed import sample_files
from .worker import check_image


def main() -> None:
    products = {p.code: p for p in master.load(settings.data_dir / "product_master.csv")}
    rows = []
    for code, product_code, f in sample_files(products.values()):
        _, findings, ai = check_image(f.read_bytes(), "image/png", products[product_code])
        rows += report_rows(code, findings)
        print(code, "| AI", ai, "|", [x.error_type for x in findings], file=sys.stderr)
    (ROOT / "output").mkdir(exist_ok=True)
    (ROOT / "output/check_results.csv").write_text(to_csv(rows), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
