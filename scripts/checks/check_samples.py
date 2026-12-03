"""Sample check.

Every transaction in outputs/samples/*.csv and every row id quoted in
audit-program.md must:
  1. exist in outputs/analytics-full/spend_clean.csv (a sample row must also
     agree with it on file, sheet_row, supplier and net amount); and
  2. exist at its sheet row in the council's workbook data/spend/<file>, sheet
     "Data to publish" (header row located by column names, as clean.py
     does), with the same supplier name and net amount (to the penny).
Failures name row ids and fields only, never supplier names.
"""
import csv

import pandas as pd

from common import ROW_ID, Check, parse_args, workbook_rows

TOL = 0.005


def same_amount(a, b):
    try:
        return abs(float(a) - float(b)) <= TOL
    except (TypeError, ValueError):
        return False


def s(v):
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def main():
    out, data = parse_args(__doc__)
    c = Check("samples")
    sp = out / "analytics-full" / "spend_clean.csv"
    if not sp.is_file():
        c.stop(f"{sp} not found")
    spend = pd.read_csv(sp, low_memory=False, dtype={"row_id": str, "file": str})
    spend = spend.drop_duplicates("row_id").set_index("row_id", drop=False)
    sdir = out / "samples"
    if not sdir.is_dir():
        c.stop(f"{sdir} not found: no pack built")
    files = sorted(sdir.glob("*.csv"))
    if not files:
        c.fail("samples/ holds no sample files")

    todo = {}  # row_id -> list of (where, sample_row or None)
    n_rows = 0
    for f in files:
        with f.open(newline="", encoding="utf-8") as fh:
            for i, row in enumerate(csv.DictReader(fh), start=2):
                n_rows += 1
                if row.get("test_id") and row["test_id"] != f.stem:
                    c.fail(f"samples/{f.name}:{i}: test_id {row['test_id']} does not match the file name")
                todo.setdefault(row.get("row_id", ""), []).append((f"samples/{f.name}:{i}", row))
    prog = out / "audit-program.md"
    n_prog = 0
    if prog.is_file():
        for ln, line in enumerate(prog.read_text(encoding="utf-8").splitlines(), start=1):
            for rid in ROW_ID.findall(line):
                n_prog += 1
                todo.setdefault(rid, []).append((f"audit-program.md:{ln}", None))
    else:
        c.fail("audit-program.md not found")

    # 1. spend_clean.csv
    by_file = {}
    for rid, uses in todo.items():
        if rid not in spend.index:
            for where, _ in uses:
                c.fail(f"{where}: {rid or '(blank row_id)'} not in spend_clean.csv")
            continue
        sc = spend.loc[rid]
        for where, row in uses:
            if row is None:
                continue
            for col in ("file", "sheet_row", "supplier_raw"):
                if s(row.get(col)) != s(sc[col]):
                    c.fail(f"{where}: {rid} {col} differs from spend_clean.csv")
            if not same_amount(row.get("net_amount"), sc["net_amount"]):
                c.fail(f"{where}: {rid} net_amount differs from spend_clean.csv")
        by_file.setdefault(sc["file"], {})[int(sc["sheet_row"])] = (rid, sc, uses)

    # 2. the council's workbook
    for fname, rows in sorted(by_file.items()):
        wb = data / "spend" / fname
        if not wb.is_file():
            for rid, _, uses in rows.values():
                c.fail(f"{uses[0][0]}: {rid} workbook {fname} not in {data / 'spend'}")
            continue
        try:
            raw = workbook_rows(wb, set(rows))
        except KeyError as e:
            c.stop(str(e))
        for n, (rid, sc, uses) in sorted(rows.items()):
            where = uses[0][0]
            r = raw.get(n)
            if r is None:
                c.fail(f"{where}: {rid} sheet row {n} is empty or missing in {fname}")
                continue
            if s(r["Supplier name"]) != s(sc["supplier_raw"]):
                c.fail(f"{where}: {rid} supplier at {fname} row {n} differs from spend_clean.csv")
            if not same_amount(r["Net amount"], sc["net_amount"]):
                c.fail(f"{where}: {rid} net amount at {fname} row {n} differs from spend_clean.csv")
    c.finish(f"{n_rows} sampled transaction(s) in {len(files)} file(s) and {n_prog} row id(s) in audit-program.md; "
             f"{len(todo)} distinct row id(s) traced to {len(by_file)} workbook(s)")


if __name__ == "__main__":
    main()
