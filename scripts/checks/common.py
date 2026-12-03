"""Shared helpers for the QA checks in scripts/checks/.

Every check takes --outputs DIR (default outputs/) and --data DIR (default data/),
prints one line per failure as `FAIL: ...`, and ends with exactly one line
    RESULT <check>: PASS — <summary>
    RESULT <check>: FAIL — <n> item(s)
    RESULT <check>: ERROR — <why it could not run>
with exit code 0, 1 or 2. run_checks.py parses that last line.
The checks fix nothing and never write to outputs/.
"""
import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from lib import EXPECTED_COLS, SHEET  # noqa: E402  (the same header and sheet clean.py uses)

ROW_ID = re.compile(r"(?<![\w!])([A-Za-z0-9_\-]+![0-9]+)\b")


def parse_args(doc):
    ap = argparse.ArgumentParser(description=doc)
    ap.add_argument("--outputs", default=str(ROOT / "outputs"))
    ap.add_argument("--data", default=str(ROOT / "data"))
    a = ap.parse_args()
    return Path(a.outputs), Path(a.data)


class Check:
    def __init__(self, name):
        self.name, self.fails = name, []

    def fail(self, msg):
        self.fails.append(msg)

    def stop(self, msg):
        print(f"RESULT {self.name}: ERROR — {msg}")
        sys.exit(2)

    def finish(self, summary):
        for f in self.fails:
            print(f"FAIL: {f}")
        if self.fails:
            print(f"RESULT {self.name}: FAIL — {len(self.fails)} item(s); {summary}")
            sys.exit(1)
        print(f"RESULT {self.name}: PASS — {summary}")
        sys.exit(0)

    def json(self, p):
        if not p.is_file():
            self.stop(f"{p} not found")
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            self.stop(f"{p} is not valid JSON: {e}")

    def text(self, p):
        if not p.is_file():
            self.stop(f"{p} not found")
        return p.read_text(encoding="utf-8")


def load_build_pack():
    p = ROOT / ".claude" / "skills" / "audit-program" / "build_pack.py"
    spec = importlib.util.spec_from_file_location("build_pack", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def workbook_rows(path, wanted):
    """{sheet_row: {column: value}} for the wanted sheet rows of one council workbook.
    The header row is located by the expected column names, as clean.py does."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if SHEET not in wb.sheetnames:
        wb.close()
        raise KeyError(f"{path.name}: sheet '{SHEET}' not found")
    idx, out = None, {}
    for rnum, row in enumerate(wb[SHEET].iter_rows(values_only=True), start=1):
        if idx is None:
            vals = ["" if v is None else str(v).strip() for v in row]
            if all(c in vals for c in EXPECTED_COLS):
                idx = {c: vals.index(c) for c in EXPECTED_COLS}
            elif rnum > 20:
                break
            continue
        if rnum in wanted:
            out[rnum] = {c: (row[i] if i < len(row) else None) for c, i in idx.items()}
    wb.close()
    if idx is None:
        raise KeyError(f"{path.name}: no header row with {EXPECTED_COLS} in the first 20 rows")
    return out


def md_tables(text):
    """Yield (header_cells, row_cells, line_no) for every markdown table row."""
    header = None
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = cells
        elif all(set(c) <= set("-: ") for c in cells):
            continue
        else:
            yield header, cells, n
