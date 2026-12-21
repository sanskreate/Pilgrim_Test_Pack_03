"""The CSV format the brief asks for: artwork,error_type,detail."""
import csv
import io


def report_rows(code: str, findings) -> list[list[str]]:
    """Warnings are left out: they ask a person to look, they aren't problems found."""
    rows = [[code, f.error_type, f"{f.detail} (rule {f.rule})"] for f in findings if f.severity == "error"]
    return rows or [[code, "NONE", "No problems found"]]


def to_csv(rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["artwork", "error_type", "detail"])
    w.writerows(rows)
    return buf.getvalue()
