"""Parse the raw Contracts Finder export into one row per notice x supplier block.

Writes outputs/analytics-full/notices.csv and contracts.json (summary).
If data/contracts.csv is absent, writes contracts.json with status 'skipped'
and exits cleanly.
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from datetime import date

import pandas as pd

from lib import (CONTRACTS, FULL, StopRun, norm_supplier, parse_dmy, sha256, supplier_display,
                 supplier_ref)

KEEP_BUYERS = {"WEST BERKSHIRE COUNCIL", "WEST BERKSHIRE"}


def ch_number(ref_type, ref):
    """Return (number, invalid_flag)."""
    if ref_type.strip() != "COMPANIES_HOUSE":
        return "", False
    r = ref.strip()
    if re.fullmatch(r"\d{1,8}", r):
        return r.zfill(8), False
    if re.fullmatch(r"[A-Za-z]{2}\d{6}", r):
        return r, False
    return "", True


def main():
    FULL.mkdir(parents=True, exist_ok=True)
    if not CONTRACTS.exists():
        (FULL / "contracts.json").write_text(json.dumps(
            {"status": "skipped", "reason": "data/contracts.csv not present"}, indent=2))
        print("contracts: skipped (data/contracts.csv not present)")
        return

    cleaning = json.loads((FULL / "cleaning.json").read_text())
    wstart = date.fromisoformat(cleaning["window"]["start"])
    wend = date.fromisoformat(cleaning["window"]["end"])

    raw = pd.read_csv(CONTRACTS, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    n_raw = len(raw)
    need = ["Notice Identifier", "Organisation Name", "Published Date", "Contract start date",
            "Contract end date", "End Date", "Awarded Value"]
    missing = [c for c in need if c not in raw.columns]
    sup_cols = [c for c in raw.columns if c.startswith("Supplier [")]
    if missing or len(sup_cols) != 1:
        raise StopRun(f"contracts.csv: missing columns {missing} or supplier column count "
                      f"{len(sup_cols)} != 1")
    sup_col = sup_cols[0]

    buyer = raw["Organisation Name"].str.strip().str.upper()
    keep_mask = buyer.isin(KEEP_BUYERS)
    kept = raw[keep_mask].copy()
    dropped = raw[~keep_mask]
    buyer_spellings = raw.loc[keep_mask, "Organisation Name"].value_counts().to_dict()
    dropped_names = dropped["Organisation Name"].value_counts().to_dict()

    # explicit date formats
    try:
        kept["pub"] = pd.to_datetime(kept["Published Date"], format="ISO8601", utc=True)
    except (ValueError, TypeError) as e:
        raise StopRun(f"contracts.csv: Published Date not ISO 8601 ({e})")
    bad = []
    for col, new in [("Contract start date", "start"), ("Contract end date", "end"),
                     ("End Date", "end_alt")]:
        vals = []
        for nid, v in zip(kept["Notice Identifier"], kept[col]):
            try:
                vals.append(parse_dmy(v))
            except ValueError:
                bad.append((col, nid))
                vals.append(None)
        kept[new] = vals
    if bad:
        raise StopRun(f"contracts.csv: {len(bad)} date(s) not D/M/Y; first {bad[0]}")

    def live(start, end):
        return (end is None or end >= wstart) and (start is None or start <= wend)

    kept["live_in_window"] = [live(s, e) for s, e in zip(kept["start"], kept["end"])]
    kept["live_alt"] = [live(s, e) for s, e in zip(kept["start"], kept["end_alt"])]
    diff_end = kept["end"] != kept["end_alt"]
    n_diff_end = int(diff_end.sum())
    n_live_change = int((kept["live_in_window"] != kept["live_alt"]).sum())

    # supplier blocks
    rows, ch_invalid, no_supplier, blocks_per_notice = [], 0, 0, []
    for _, n in kept.iterrows():
        packed = n[sup_col].strip()
        if not packed:
            no_supplier += 1
            blocks_per_notice.append(0)
            continue
        if not (packed.startswith("[") and packed.endswith("]")):
            raise StopRun(f"contracts.csv notice {n['Notice Identifier']}: supplier field "
                          f"not bracketed")
        blocks = packed[1:-1].split("][")
        blocks_per_notice.append(len(blocks))
        for bi, b in enumerate(blocks, start=1):
            fields = b.split("|")
            if len(fields) != 6:
                raise StopRun(f"contracts.csv notice {n['Notice Identifier']} block {bi}: "
                              f"{len(fields)} pipe fields, expected 6")
            ch, inval = ch_number(fields[2], fields[3])
            ch_invalid += int(inval)
            rows.append({
                "notice_id": n["Notice Identifier"],
                "organisation": n["Organisation Name"],
                "title": n.get("Title", ""),
                "published_date": n["pub"].date().isoformat(),
                "published_year": n["pub"].year,
                "start": n["start"].isoformat() if n["start"] else "",
                "end": n["end"].isoformat() if n["end"] else "",
                "end_date_alt": n["end_alt"].isoformat() if n["end_alt"] else "",
                "awarded_value": n["Awarded Value"],
                "live_in_window": bool(n["live_in_window"]),
                "block": bi,
                "n_suppliers_on_notice": len(blocks),
                "supplier_name": fields[0].strip(),
                "supplier_norm": norm_supplier(fields[0]),
                "supplier_display": supplier_display(fields[0]),
                "supplier_ref": supplier_ref(norm_supplier(fields[0])),
                "ref_type": fields[2].strip(),
                "ch_number": ch,
            })
    out = pd.DataFrame(rows)
    out.to_csv(FULL / "notices.csv", index=False)

    per_year = kept["pub"].dt.year.value_counts().sort_index()
    per_year_d = {int(k): int(v) for k, v in per_year.items()}
    med = statistics.median(per_year_d.values()) if per_year_d else 0
    thin = [y for y, c in per_year_d.items() if c < med / 2]
    warn = None
    reasons = []
    if n_raw == 1000:
        reasons.append("raw row count is exactly 1,000 (export cap hit)")
    if thin or n_raw == 1000:
        yrs = ", ".join(str(y) for y in thin) if thin else "all years"
        warn = (f"Notice coverage looks thin for {yrs}: recent contracts may be missing from "
                f"this export (export cap or notices published only on another platform), so "
                f"'no matching notice found' is weaker evidence for those years.")

    summary = {
        "status": "run",
        "file": "data/contracts.csv",
        "sha256": sha256(CONTRACTS),
        "raw_rows": n_raw,
        "kept_notices": int(len(kept)),
        "dropped_notices": int(len(dropped)),
        "kept_buyer_spellings": buyer_spellings,
        "dropped_buyer_names": dropped_names,
        "notice_supplier_rows": int(len(out)),
        "notices_without_supplier": no_supplier,
        "max_blocks_on_notice": max(blocks_per_notice) if blocks_per_notice else 0,
        "notices_single_block": sum(1 for b in blocks_per_notice if b == 1),
        "live_in_window_notices": int(kept["live_in_window"].sum()),
        "per_publication_year": per_year_d,
        "median_per_year": med,
        "thin_years": thin,
        "coverage_warning": warn,
        "coverage_warning_basis": reasons + ([f"years below half the median ({med}) of yearly counts"] if thin else []),
        "end_date_discrepancy": {
            "used_column": "Contract end date",
            "notices_with_different_End_Date": n_diff_end,
            "notices_changing_live_status": n_live_change},
        "ch_invalid": ch_invalid,
        "companies_house_join": "not possible: spend data has no company number",
        "awarded_value_zero_note": "Awarded Value 0/0.00 is common (frameworks, multi-lot) and "
                                   "does not mean 'no contract'",
    }
    (FULL / "contracts.json").write_text(json.dumps(summary, indent=2))

    print(f"contracts raw {n_raw}, kept {len(kept)} ({buyer_spellings}), dropped {len(dropped)}")
    print(f"dropped buyers: {dropped_names}")
    print(f"notice-supplier rows {len(out)}, notices without supplier {no_supplier}, "
          f"single-block {summary['notices_single_block']}, max blocks {summary['max_blocks_on_notice']}")
    print(f"live in window: {summary['live_in_window_notices']}")
    print(f"per year: {per_year_d}; thin: {thin}")
    print(f"End Date differs: {n_diff_end}; live status changes: {n_live_change}; ch_invalid {ch_invalid}")
    if warn:
        print("WARNING:", warn)


if __name__ == "__main__":
    try:
        main()
    except StopRun as e:
        print(f"STOP: {e}", file=sys.stderr)
        sys.exit(2)
