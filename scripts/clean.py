"""Clean the monthly spend workbooks.

Writes outputs/analytics-full/spend_clean.csv, exclusions.csv,
public_body_names.csv, narrative_tag_crosstab.csv and cleaning.json
(the cleaning summary that analyse.py folds into analytics.json).
Prints aggregates only.
"""
from __future__ import annotations

import calendar
import json
import re
import sys
from collections import Counter
from datetime import date

import openpyxl
import pandas as pd

from lib import (EXPECTED_COLS, FULL, SHEET, SPEND_DIR, StopRun, norm_supplier,
                 parse_spend_date, sha256, supplier_display, supplier_ref)

PENSION_NARR_EXACT = {"Council Tax Court Orders", "Court Order Control"}
PENSION_NARR_CONTAINS = ("LGPS", "AVC")
TRANSFER_CATEGORY = "Transfer Payment"
PUBLIC_NARR = {
    "Payments to Other Local Authorities (excl Joint Arrangements)",
    "Payments to NHS (excl Joint Arrangement)",
    "Joint Arrangements (with Other Local Authorities or NHS)",
}
PUBLIC_MARKERS = [
    ("COUNCIL", re.compile(r"\bCOUNCIL\b(?! FOR\b)")),
    ("BOROUGH OF", re.compile(r"\bBOROUGH OF\b")),
    ("NHS", re.compile(r"\bNHS\b")),
    ("INTEGRATED CARE BOARD", re.compile(r"\bINTEGRATED CARE BOARD\b")),
    ("HMRC", re.compile(r"\bHMRC\b")),
    ("HM REVENUE", re.compile(r"\bHM REVENUE\b")),
    ("POLICE", re.compile(r"\bPOLICE\b")),
    ("FIRE AND RESCUE", re.compile(r"\bFIRE AND RESCUE\b")),
]
GRANT_NARR = "Grants"
AGENCY_NARR = "Agency & Temporary Staff"
PLACEMENT_CATEGORY = "Third Party Payments"
PLACEMENT_NARR = {"Private Contractors", "Private Contractors Additional Cost",
                  "Voluntary Associations", "Other agencies"}
PLACEMENT_SERVICES = {"Adult Social Care", "Children's Social Care", "Education & SEND",
                      "Education (DSG Funded) & Other Education Grants"}
PREMISES_CATEGORY = "Premises"

KNOWN_NARR = (PENSION_NARR_EXACT | PUBLIC_NARR | {GRANT_NARR, AGENCY_NARR} | PLACEMENT_NARR)


def s(v):
    return "" if v is None else str(v).strip()


def read_workbook(path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if SHEET not in wb.sheetnames:
        raise StopRun(f"{path.name}: sheet '{SHEET}' not found (sheets: {wb.sheetnames})")
    ws = wb[SHEET]
    header_row, idx, extra = None, None, []
    rows = []
    for rnum, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if header_row is None:
            if rnum > 20:
                break
            vals = [s(v) for v in row]
            if all(c in vals for c in EXPECTED_COLS):
                header_row = rnum
                idx = {c: vals.index(c) for c in EXPECTED_COLS}
                extra = [v for v in vals if v and v not in EXPECTED_COLS]
            continue
        if row is None or all(v is None or (isinstance(v, str) and v.strip() == "") for v in row):
            continue
        rec = {c: (row[i] if i < len(row) else None) for c, i in idx.items()}
        rec["sheet_row"] = rnum
        rows.append(rec)
    wb.close()
    if header_row is None:
        raise StopRun(f"{path.name}: no header row with all six expected columns "
                      f"{EXPECTED_COLS} within the first 20 rows")
    return header_row, extra, rows


def main():
    files = sorted(SPEND_DIR.glob("*.xlsx"))
    files = [f for f in files if not f.name.startswith("~$")]
    if not files:
        raise StopRun("no workbooks in data/spend/*.xlsx")
    FULL.mkdir(parents=True, exist_ok=True)

    recs, file_info = [], []
    for f in files:
        header_row, extra, rows = read_workbook(f)
        no_date = [r for r in rows if r["Date"] is None or s(r["Date"]) == ""]
        no_amt = [r for r in rows if r["Net amount"] is None or s(r["Net amount"]) == ""]
        if no_date or no_amt:
            first = (no_date + no_amt)[0]["sheet_row"]
            raise StopRun(f"{f.name}: {len(no_date)} row(s) with no Date and {len(no_amt)} with "
                          f"no Net amount; first row_id {f.stem}!{first}")
        unparsed, nonnum = [], []
        n_text_dates = 0
        for r in rows:
            if isinstance(r["Date"], str):
                n_text_dates += 1
            d = parse_spend_date(r["Date"])
            if d is None:
                unparsed.append(r["sheet_row"])
            r["date"] = d
            a = r["Net amount"]
            if isinstance(a, bool) or not isinstance(a, (int, float)):
                nonnum.append(r["sheet_row"])
            r["file"] = f.name
            r["stem"] = f.stem
        if unparsed:
            raise StopRun(f"{f.name}: {len(unparsed)} Date value(s) not a datetime and not "
                          f"%m/%d/%y or %m/%d/%Y; first row_id {f.stem}!{unparsed[0]}")
        if nonnum:
            raise StopRun(f"{f.name}: {len(nonnum)} non-numeric Net amount value(s); "
                          f"first row_id {f.stem}!{nonnum[0]}")
        months = Counter((r["date"].year, r["date"].month) for r in rows)
        file_month = months.most_common(1)[0][0]
        outside = [r for r in rows if (r["date"].year, r["date"].month) != file_month]
        file_info.append({"file": f.name, "sha256": sha256(f), "header_row": header_row,
                          "extra_columns": extra, "rows": len(rows),
                          "text_dates": n_text_dates,
                          "file_month": f"{file_month[0]}-{file_month[1]:02d}",
                          "rows_outside_file_month": len(outside),
                          "outside_row_ids": [f"{r['stem']}!{r['sheet_row']}" for r in outside][:20],
                          "outside_row_ids_truncated": len(outside) > 20,
                          "outside_share": round(len(outside) / len(rows), 6) if rows else 0})
        recs.extend(rows)

    # ---------------- spend window ----------------
    # A file's month is the month most of its rows fall in. Rows outside it are
    # kept and reported; stop only if they exceed 1% of that file's rows. The
    # window comes from the files' months, never from outlying rows.
    n_months = len(files)
    over = [x for x in file_info if x["outside_share"] > 0.01]
    if over:
        raise StopRun("rows dated outside their file's month exceed 1% of the file: "
                      + "; ".join(f"{x['file']} ({x['file_month']}): {x['rows_outside_file_month']} "
                                  f"of {x['rows']}, first {x['outside_row_ids'][:1]}" for x in over))
    fmonths = sorted({tuple(int(p) for p in x["file_month"].split("-")) for x in file_info})
    if len(fmonths) != n_months:
        raise StopRun(f"{n_months} workbooks but {len(fmonths)} distinct file months "
                      f"{[(x['file'], x['file_month']) for x in file_info]}")
    (y0, m0), (y1, m1) = fmonths[0], fmonths[-1]
    wstart = date(y0, m0, 1)
    wend = date(y1, m1, calendar.monthrange(y1, m1)[1])
    span = (y1 - y0) * 12 + m1 - m0 + 1
    if span != n_months:
        raise StopRun(f"file months {wstart}..{wend} span {span} months, not {n_months} "
                      f"consecutive months (files: {[(x['file'], x['file_month']) for x in file_info]})")
    all_dates = [r["date"] for r in recs]
    outside_window = sum(1 for d in all_dates if d < wstart or d > wend)

    # ---------------- build frame ----------------
    df = pd.DataFrame([{
        "row_id": f"{r['stem']}!{r['sheet_row']}",
        "file": r["file"], "sheet_row": r["sheet_row"],
        "service": s(r["Service"]), "category": s(r["Expenditure category"]),
        "narrative": s(r["Narrative"]), "date": r["date"].isoformat(),
        "net_amount": float(r["Net amount"]),
        "supplier_raw": s(r["Supplier name"]),
    } for r in recs])
    df["supplier_norm"] = df["supplier_raw"].map(norm_supplier)
    df["supplier_display"] = df["supplier_raw"].map(supplier_display)
    df["supplier_ref"] = df["supplier_norm"].map(supplier_ref)
    rows_read = len(df)
    negatives = int((df["net_amount"] < 0).sum())
    under500 = int(((df["net_amount"] >= 0) & (df["net_amount"] < 500)).sum())

    # ---------------- exclusions ----------------
    is_grant = df["narrative"] == GRANT_NARR
    redacted = df["supplier_raw"].str.lower() == "redacted"
    pension = (df["narrative"].str.contains("|".join(PENSION_NARR_CONTAINS), regex=True)
               | df["narrative"].isin(PENSION_NARR_EXACT)
               | (df["category"] == TRANSFER_CATEGORY))

    def marker(n):
        for lab, rx in PUBLIC_MARKERS:
            if rx.search(n):
                return lab
        return ""
    df["pb_marker"] = df["supplier_norm"].map(marker)
    pb_name = df["pb_marker"] != ""
    pb_narr = df["narrative"].isin(PUBLIC_NARR)

    reason = pd.Series("", index=df.index)
    reason[redacted] = "redacted_supplier"
    m2 = (reason == "") & pension & ~is_grant
    reason[m2] = "pension_statutory"
    m3 = (reason == "") & (pb_narr | pb_name) & ~is_grant
    reason[m3] = "public_body"
    df["excl_reason"] = reason
    df["public_body_name"] = pb_name & (reason == "")

    excl = df[df["excl_reason"] != ""].copy()
    excl["redacted_grant"] = (excl["excl_reason"] == "redacted_supplier") & (excl["narrative"] == GRANT_NARR)
    excl[["row_id", "excl_reason", "redacted_grant", "net_amount"]].rename(
        columns={"excl_reason": "reason"}).to_csv(FULL / "exclusions.csv", index=False)

    excluded_by_reason = {
        k: {"rows": int(len(g)), "gbp": round(float(g["net_amount"].sum()), 2)}
        for k, g in excl.groupby("excl_reason")}
    rg = excl[excl["redacted_grant"]]
    excluded_by_reason.setdefault("redacted_supplier", {"rows": 0, "gbp": 0.0})
    excluded_by_reason["redacted_supplier"]["of_which_redacted_grant"] = {
        "rows": int(len(rg)), "gbp": round(float(rg["net_amount"].sum()), 2)}

    # public body names caught by name markers (excluded or kept as grant)
    pbn = df[pb_name & (df["excl_reason"].isin(["public_body", ""]))].copy()
    pbn["kept_as_grant"] = pbn["excl_reason"] == ""
    pbn_out = (pbn.groupby(["supplier_norm", "pb_marker"])
               .agg(supplier_raw_example=("supplier_raw", "first"),
                    rows=("row_id", "size"), gbp=("net_amount", "sum"),
                    rows_kept_as_grant=("kept_as_grant", "sum"),
                    gbp_kept_as_grant=("net_amount", lambda x: x[pbn.loc[x.index, "kept_as_grant"]].sum()))
               .reset_index().sort_values("gbp", ascending=False))
    pbn_out.to_csv(FULL / "public_body_names.csv", index=False)

    # ---------------- tags ----------------
    kept = df[df["excl_reason"] == ""].copy()
    tag = pd.Series("general_procurement", index=kept.index)
    prem = kept["category"] == PREMISES_CATEGORY
    plac = ((kept["category"] == PLACEMENT_CATEGORY) & kept["narrative"].isin(PLACEMENT_NARR)
            & kept["service"].isin(PLACEMENT_SERVICES))
    agen = kept["narrative"] == AGENCY_NARR
    gran = kept["narrative"] == GRANT_NARR
    tag[prem] = "premises"
    tag[plac] = "placement"
    tag[agen] = "agency_staff"
    tag[gran] = "grant"
    kept["tag"] = tag

    no_cat = kept[kept["category"] == ""]
    cols = ["row_id", "file", "sheet_row", "service", "category", "narrative", "date",
            "net_amount", "supplier_raw", "supplier_norm", "tag", "public_body_name",
            "supplier_display", "supplier_ref"]
    kept[cols].to_csv(FULL / "spend_clean.csv", index=False)

    ct = pd.crosstab(kept["narrative"], kept["tag"])
    ct = ct.loc[ct.sum(axis=1).sort_values(ascending=False).index]
    ct.to_csv(FULL / "narrative_tag_crosstab.csv")

    all_narr = sorted(set(df["narrative"]))
    unmapped_narr = [n for n in all_narr
                     if n not in KNOWN_NARR and not any(p in n for p in PENSION_NARR_CONTAINS)]
    unmapped_serv = sorted(set(df["service"]) - PLACEMENT_SERVICES)

    kept_by_tag = {k: {"rows": int(len(g)), "gbp": round(float(g["net_amount"].sum()), 2)}
                   for k, g in kept.groupby("tag")}

    summary = {
        "files": file_info,
        "rows_read": rows_read,
        "rows_kept": int(len(kept)),
        "gbp_read": round(float(df["net_amount"].sum()), 2),
        "gbp_kept": round(float(kept["net_amount"].sum()), 2),
        "window": {"start": wstart.isoformat(), "end": wend.isoformat(), "n_months": n_months,
                   "annualisation_factor": 12 / n_months,
                   "annualisation_label": "annualised estimate"},
        "excluded_by_reason": excluded_by_reason,
        "kept_by_tag": kept_by_tag,
        "public_body_name_rows_kept_as_grant": int(kept["public_body_name"].sum()),
        "public_body_names_file": "outputs/analytics-full/public_body_names.csv",
        "public_body_names_distinct": int(len(pbn_out)),
        "kept_no_category": {"rows": int(len(no_cat)),
                             "gbp": round(float(no_cat["net_amount"].sum()), 2),
                             "narratives": no_cat["narrative"].value_counts().to_dict()},
        "unmapped_narratives": unmapped_narr,
        "unmapped_services": unmapped_serv,
        "amount_checks": {"negative": negatives, "under_500": under500},
        "date_anomalies": {
            "rows_outside_file_month": {x["file"]: x["rows_outside_file_month"] for x in file_info},
            "outside_row_ids": {x["file"]: x["outside_row_ids"] for x in file_info
                                if x["rows_outside_file_month"]},
            "rows_outside_window": outside_window,
            "handling": ("rows dated outside their file's month are kept and reported; the run "
                         "stops only above 1% of a file; the window is built from the files' "
                         "months, not from outlying rows"),
            "text_dates": sum(x["text_dates"] for x in file_info)},
        "extra_columns": {x["file"]: x["extra_columns"] for x in file_info if x["extra_columns"]},
        "narrative_tag_crosstab_file": "outputs/analytics-full/narrative_tag_crosstab.csv",
    }
    (FULL / "cleaning.json").write_text(json.dumps(summary, indent=2, default=str))

    # ---------------- print aggregates ----------------
    print(f"files: {[(x['file'], x['header_row'], x['rows']) for x in file_info]}")
    print(f"extra columns: {summary['extra_columns'] or 'none'}")
    print(f"window {wstart}..{wend}, n_months={n_months}, factor={12 / n_months}")
    print(f"date anomalies: {summary['date_anomalies']['rows_outside_file_month']}, "
          f"outside window: {outside_window}, text dates: {summary['date_anomalies']['text_dates']}")
    print(f"amounts: negatives={negatives}, under £500={under500}")
    print(f"rows read {rows_read}, kept {len(kept)}")
    print("excluded:", json.dumps(excluded_by_reason))
    print("kept by tag:", json.dumps(kept_by_tag))
    print(f"public-body names distinct: {len(pbn_out)}; grant rows kept with public_body_name: "
          f"{summary['public_body_name_rows_kept_as_grant']}")
    print(f"kept rows with no category: {summary['kept_no_category']}")
    print(f"unmapped narratives: {len(unmapped_narr)}, unmapped services: {len(unmapped_serv)}")
    print("narrative x tag crosstab (top 20 narratives by count; full in file):")
    print(ct.head(20).to_string())


if __name__ == "__main__":
    try:
        main()
    except StopRun as e:
        print(f"STOP: {e}", file=sys.stderr)
        sys.exit(2)
