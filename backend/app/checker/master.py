"""Loads product_master.csv."""
import csv
from pathlib import Path

from .rules import Product


def _split(s: str) -> list[str]:
    return [x.strip() for x in s.split(";") if x.strip()]


def load(path: Path) -> list[Product]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [Product(r["product_code"], r["product_name"], r["variant"], r["net_quantity"], float(r["mrp_inr"]),
                        _split(r["ingredients_in_order"]), _split(r["approved_claims"])) for r in csv.DictReader(f)]
