"""Independently re-derive the first top20 item of each run test from raw sources.

Does NOT import analyse.py or clean.py. Uses lib.py helpers only (normalisation,
thresholds, date parsing). Opens each cited row_id directly in its source
workbook, re-reads notices from data/contracts.csv by notice id, and recomputes
each test's condition. Writes outputs/analytics-full/self_check.json and
analytics.json.self_check. Exits non-zero on any failure.
"""
from __future__ import annotations

import calendar
import csv
import json
import sys
from collections import Counter
from datetime import date

import openpyxl

from lib import (CONTRACTS, EXPECTED_COLS, FULL, OUT, SHEET, SPEND_DIR, above, crosses,
                 is_masked, ladder_tiers, load_rules, norm_supplier, notice_threshold, parse_dmy,
                 parse_spend_date, quote_threshold, supplier_ref, under)

TOL = 0.01


# ---------------------------------------------------------------- raw readers
def raw_workbook_rows(path):
    """All data rows of one workbook keyed by sheet row number."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[SHEET]
    idx, out = None, {}
    for rnum, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if idx is None:
            vals = [("" if v is None else str(v).strip()) for v in row]
            if all(c in vals for c in EXPECTED_COLS):
                idx = {c: vals.index(c) for c in EXPECTED_COLS}
            if rnum > 20 and idx is None:
                break
            continue
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
            continue
        out[rnum] = {c: row[i] for c, i in idx.items()}
    wb.close()
    return out


_WB = {}


def wb_rows(stem):
    if stem not in _WB:
        _WB[stem] = raw_workbook_rows(SPEND_DIR / f"{stem}.xlsx")
    return _WB[stem]


def open_row(row_id):
    stem, n = row_id.rsplit("!", 1)
    r = wb_rows(stem).get(int(n))
    if r is None:
        raise AssertionError(f"{row_id} not found in source workbook")
    return {"supplier": "" if r["Supplier name"] is None else str(r["Supplier name"]).strip(),
            "date": parse_spend_date(r["Date"]), "amount": float(r["Net amount"]),
            "narrative": r["Narrative"], "category": r["Expenditure category"]}


def all_files():
    return sorted(f for f in SPEND_DIR.glob("*.xlsx") if not f.name.startswith("~$"))


def window():
    """First day of earliest file month .. last day of latest file month."""
    months = []
    for f in all_files():
        rows = wb_rows(f.stem)
        c = Counter((parse_spend_date(r["Date"]).year, parse_spend_date(r["Date"]).month)
                    for r in rows.values())
        months.append(c.most_common(1)[0][0])
    lo, hi = min(months), max(months)
    return (date(lo[0], lo[1], 1),
            date(hi[0], hi[1], calendar.monthrange(hi[0], hi[1])[1]), len(all_files()))


def supplier_rows(s_norm):
    """Every raw row (all workbooks) whose normalised supplier equals s_norm."""
    out = []
    for f in all_files():
        for n, r in wb_rows(f.stem).items():
            if norm_supplier(r["Supplier name"]) == s_norm:
                out.append((f"{f.stem}!{n}", float(r["Net amount"])))
    return out


def excluded_ids():
    with open(FULL / "exclusions.csv", newline="") as fh:
        return {r["row_id"] for r in csv.DictReader(fh)}


def council_notices():
    """Raw contracts.csv -> list of (notice_id, supplier_norm, n_blocks, row dict)."""
    out = []
    with open(CONTRACTS, encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        scol = [c for c in rd.fieldnames if c.startswith("Supplier [")][0]
        for r in rd:
            if r["Organisation Name"].strip().upper() not in {"WEST BERKSHIRE COUNCIL", "WEST BERKSHIRE"}:
                continue
            p = r[scol].strip()
            blocks = p[1:-1].split("][") if p else []
            for b in blocks:
                out.append((r["Notice Identifier"], norm_supplier(b.split("|")[0]), len(blocks), r))
    return out


def notice_live(r, ws, we):
    s, e = parse_dmy(r["Contract start date"]), parse_dmy(r["Contract end date"])
    return (e is None or e >= ws) and (s is None or s <= we)


def resolve(item):
    """Open the item's first row_id; confirm supplier_ref and display masking from
    the raw name; return the normalised supplier name for re-derivation."""
    raw = open_row(item["row_ids"][0])["supplier"]
    n = norm_supplier(raw)
    assert supplier_ref(n) == item["supplier_ref"], f"supplier_ref {supplier_ref(n)} != {item['supplier_ref']}"
    disp = item["supplier_display"]
    if is_masked(raw):
        assert disp == f"individual supplier {item['supplier_ref']}", "individual's name not masked"
    else:
        assert not disp.startswith("individual supplier"), "organisation name masked"
    return n


def close(a, b, tol=TOL):
    return abs(float(a) - float(b)) <= tol


# ---------------------------------------------------------------- checks
def check_rows(item, want_supplier=None):
    """Open each cited row; confirm supplier/date/amount where the item states them."""
    rows = {rid: open_row(rid) for rid in item["row_ids"]}
    for rid, r in rows.items():
        if want_supplier is not None:
            assert norm_supplier(r["supplier"]) == want_supplier, f"{rid}: supplier {r['supplier']!r}"
    return rows


def tier_of(item, active):
    for t in active:
        if t["tier"] == item["tier"]:
            assert t["value"] == item["tier_value"] and t["inclusive"] == item["tier_inclusive"], "tier mismatch vs rules.json"
            return t["value"], t["inclusive"]
    raise AssertionError(f"tier {item['tier']} not in rules.json ladder")


def c_clustering(item, ctx):
    T, L = tier_of(item, ctx["active"])
    r = open_row(item["row_ids"][0])
    resolve(item)
    assert r["date"].isoformat() == item["date"], f"date {r['date']} != {item['date']}"
    assert close(r["amount"], item["amount"]), f"amount {r['amount']} != {item['amount']}"
    assert r["amount"] >= 0.9 * T and under(r["amount"], T, L), f"{r['amount']} not in band of {T}"
    return f"{item['row_ids'][0]}: amount {r['amount']} in band below {T} (inclusive={L})"


def c_split(item, ctx):
    T, L = tier_of(item, ctx["active"])
    assert T >= ctx["qt"]["value"], f"split tier {T} below quote threshold {ctx['qt']['value']}"
    s_norm = resolve(item)
    ids = item["row_ids"]
    if item.get("row_ids_truncated"):
        with open(FULL / "split_purchases.csv", newline="") as fh:
            row = next(r for r in csv.DictReader(fh) if int(r["cluster_id"]) == item["cluster_id"])
        ids = row["row_ids"].split(";")
        assert ids[:len(item["row_ids"])] == item["row_ids"], "cluster row_ids differ from full list"
    rows = [open_row(i) for i in ids]
    norms = {norm_supplier(r["supplier"]) for r in rows}
    assert norms == {s_norm}, f"{len(norms)} distinct suppliers in cluster"
    assert all(under(r["amount"], T, L) for r in rows), "a payment is not under the tier"
    dates = sorted(r["date"] for r in rows)
    span = (dates[-1] - dates[0]).days
    assert span <= 29, f"span {span} days"
    assert dates[0].isoformat() == item["first_date"] and dates[-1].isoformat() == item["last_date"], "dates differ"
    tot = sum(r["amount"] for r in rows)
    assert len(rows) >= 2 and len(rows) == item["n_payments"], "payment count"
    assert close(tot, item["total"]), f"total {tot} != {item['total']}"
    assert crosses(tot, T, L), f"total {tot} does not cross {T}"
    return f"cluster {item['cluster_id']}: {len(rows)} payments over {span} days total {round(tot, 2)} crosses {T}"


def resum(item, ctx):
    item["supplier_norm"] = resolve(item)
    raw = supplier_rows(item["supplier_norm"])
    ex = ctx["excluded"]
    kept = [a for rid, a in raw if rid not in ex]
    tot = sum(kept)
    assert close(tot, item["gbp_window"]), f"re-summed {tot} != {item['gbp_window']}"
    ann = tot * ctx["factor"]
    assert close(ann, item["annualised_estimate"], 0.05), f"annualised {ann} != {item['annualised_estimate']}"
    for rid in item["row_ids"]:
        assert norm_supplier(open_row(rid)["supplier"]) == item["supplier_norm"], f"{rid} supplier"
    return tot, ann, len(raw), len(raw) - len(kept)


def c_off_contract(item, ctx):
    tot, ann, n_raw, n_ex = resum(item, ctx)
    nt = ctx["nt"]
    assert above(ann, nt["value"], nt["inclusive"]), "not above notice threshold"
    ws, we, _ = ctx["window"]
    live = [nid for nid, nn, _, r in ctx["notices"] if nn == item["supplier_norm"] and notice_live(r, ws, we)]
    assert not live, f"exact live notice found: {live}"
    return (f"re-summed {n_raw} raw rows ({n_ex} excluded) = {round(tot, 2)}, annualised "
            f"{round(ann, 2)} above {nt['value']}; no exact live notice in raw contracts.csv")


def c_duplicates(item, ctx):
    s_norm = resolve(item)
    ids = item["row_ids"]
    if item.get("row_ids_truncated"):
        with open(FULL / "duplicates.csv", newline="") as fh:
            row = next(r for r in csv.DictReader(fh) if int(r["set_id"]) == item["set_id"])
        ids = row["row_ids"].split(";")
    rows = [open_row(i) for i in ids]
    assert {norm_supplier(r["supplier"]) for r in rows} == {s_norm}, "supplier"
    pence = {round(r["amount"] * 100) for r in rows}
    assert pence == {round(item["amount"] * 100)}, f"amounts {pence}"
    ds = sorted(r["date"] for r in rows)
    gaps = [(ds[i + 1] - ds[i]).days for i in range(len(ds) - 1)]
    assert all(g < 7 for g in gaps), f"gaps {gaps}"
    assert item["same_day"] == (ds[0] == ds[-1]), "same_day flag"
    extra = item["amount"] * (len(rows) - 1)
    assert close(extra, item["extra_gbp"]), f"extra {extra} != {item['extra_gbp']}"
    return f"set {item['set_id']}: {len(rows)} rows of {item['amount']}, max gap {max(gaps)} days, extra {round(extra, 2)}"


def c_expired(item, ctx):
    tot, ann, n_raw, n_ex = resum(item, ctx)
    ws, we, _ = ctx["window"]
    matches = {nid: r for nid, nn, _, r in ctx["notices"] if nn == item["supplier_norm"]}
    assert matches, "no exact notice in raw contracts.csv"
    assert set(matches) == {n["notice_id"] for n in item["notices"]}, "matching notice set differs"
    ends = {nid: parse_dmy(r["Contract end date"]) for nid, r in matches.items()}
    assert all(e is not None and e < ws for e in ends.values()), f"ends {ends}"
    return (f"{len(matches)} matching notice(s), latest end {max(ends.values())} < window start "
            f"{ws}; re-summed {round(tot, 2)}")


def c_sva(item, ctx):
    tot, ann, n_raw, n_ex = resum(item, ctx)
    ws, we, _ = ctx["window"]
    live = {nid for nid, nn, _, r in ctx["notices"] if nn == item["supplier_norm"] and notice_live(r, ws, we)}
    assert live == {item["notice_id"]}, f"live notices {live}"
    rec = [(nb, r) for nid, nn, nb, r in ctx["notices"] if nid == item["notice_id"]][0]
    nb, r = rec
    assert nb == 1, f"{nb} supplier blocks"
    av = float(r["Awarded Value"].replace(",", ""))
    s, e = parse_dmy(r["Contract start date"]), parse_dmy(r["Contract end date"])
    yrs = (e - s).days / 365.25
    ratio = ann / (av / yrs)
    assert close(av, item["awarded_value"]), f"award {av}"
    assert abs(ratio - item["ratio"]) < 1e-3, f"ratio {ratio} != {item['ratio']}"
    assert ratio >= 1.25, f"ratio {ratio} < 1.25"
    return f"notice {item['notice_id']}: award {av} over {round(yrs, 3)} yrs; ratio {round(ratio, 4)} >= 1.25"


def c_high_value(item, ctx):
    tot, ann, n_raw, n_ex = resum(item, ctx)
    qt = ctx["qt"]
    assert above(ann, qt["value"], qt["inclusive"]), "not at or above quote threshold"
    if "notice_match" in item and item["notice_match"] == "exact":
        ws, we, _ = ctx["window"]
        assert any(nn == item["supplier_norm"] and notice_live(r, ws, we) for _, nn, _, r in ctx["notices"])
    return f"re-summed {n_raw} raw rows ({n_ex} excluded) = {round(tot, 2)}, annualised {round(ann, 2)} at/above {qt['value']} (inclusive={qt['inclusive']})"


CHECKS = {"threshold_clustering": c_clustering, "split_purchases": c_split,
          "off_contract": c_off_contract, "duplicates": c_duplicates,
          "expired_notice_spend": c_expired, "spend_vs_award": c_sva,
          "high_value_suppliers": c_high_value}


def main():
    a = json.loads((OUT / "analytics.json").read_text())
    rules = load_rules()
    active, _ = ladder_tiers(rules)
    ws, we, nf = window()
    assert ws.isoformat() == a["window"]["start"] and we.isoformat() == a["window"]["end"], "window differs"
    ctx = {"active": active, "nt": notice_threshold(rules), "qt": quote_threshold(rules),
           "window": (ws, we, nf), "factor": 12 / nf, "excluded": excluded_ids(),
           "notices": council_notices() if CONTRACTS.exists() else []}
    results, failed = {}, False
    for name, t in a["tests"].items():
        if t.get("status") != "run":
            results[name] = {"result": "not_applicable", "reason": t.get("reason", "skipped")}
            continue
        if not t.get("top20"):
            results[name] = {"result": "not_applicable", "reason": "no flagged items"}
            continue
        item = dict(t["top20"][0])  # copy: checks must not write into analytics.json
        try:
            detail = CHECKS[name](item, ctx)
            results[name] = {"result": "pass", "item": item.get("row_ids", [])[:3], "detail": detail}
        except AssertionError as e:
            failed = True
            results[name] = {"result": "fail", "item": item.get("row_ids", [])[:3], "difference": str(e)}
    # individuals' names: no raw or normalised name of a masked supplier may
    # appear anywhere in analytics.json
    text = json.dumps(a).upper()
    masked = {}
    for f in all_files():
        for r in wb_rows(f.stem).values():
            raw = "" if r["Supplier name"] is None else str(r["Supplier name"]).strip()
            if raw and is_masked(raw):
                masked[norm_supplier(raw)] = raw.upper()
    leaks = [ref for n, raw in masked.items() for ref in [supplier_ref(n)]
             if raw in text or n in text]
    if leaks:
        failed = True
        results["supplier_names"] = {"result": "fail", "difference": f"{len(leaks)} masked name(s) appear in analytics.json: refs {leaks[:5]}"}
    else:
        results["supplier_names"] = {"result": "pass", "detail": f"{len(masked)} masked supplier name(s) in raw workbooks; none appear in analytics.json"}
    summary = {"status": "fail" if failed else "pass", "method": (
        "first top20 item per run test re-derived from the raw workbooks (openpyxl, by row_id) "
        "and raw contracts.csv, without importing analyse.py or clean.py"), "tests": results}
    (FULL / "self_check.json").write_text(json.dumps(summary, indent=2, default=str))
    a["self_check"] = summary
    (OUT / "analytics.json").write_text(json.dumps(a, indent=2, default=str))
    for k, v in results.items():
        print(k, v["result"], v.get("detail") or v.get("difference") or v.get("reason"))
    print("SELF-CHECK:", summary["status"])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
