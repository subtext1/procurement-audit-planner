"""Run the risk-indicator tests and write outputs/analytics.json + full lists.

Inputs: outputs/analytics-full/spend_clean.csv, cleaning.json (clean.py),
notices.csv, contracts.json (parse_contracts.py), outputs/rules.json.
Prints aggregates only.
"""
from __future__ import annotations

import difflib
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from itertools import combinations

from lib import (FULL, OUT, RULES, StopRun, band_of, crosses, above, is_masked, ladder_tiers,
                 load_rules, notice_threshold, quote_threshold, sha256, supplier_display,
                 supplier_ref, threshold_list, trading_name, under, value_bands)

TOP = 20
MAX_IDS = 20


def gbp(x):
    return round(float(x), 2)


def by_tag(df, tag_col="tag", amt_col="amount"):
    if df.empty:
        return {}
    g = df.groupby(tag_col)[amt_col].agg(["size", "sum"])
    return {k: {"count": int(r["size"]), "gbp": gbp(r["sum"])} for k, r in g.iterrows()}


def ids_for(rows_df, amt_col="net_amount"):
    r = rows_df.sort_values([amt_col, "row_id"], ascending=[False, True])
    ids = r["row_id"].tolist()
    return ids[:MAX_IDS], len(ids) > MAX_IDS


def main():
    rules = load_rules()
    spend = pd.read_csv(FULL / "spend_clean.csv", dtype={"supplier_norm": str, "supplier_raw": str,
                        "supplier_display": str, "supplier_ref": str}, keep_default_na=False)
    spend["net_amount"] = spend["net_amount"].astype(float)
    spend["d"] = pd.to_datetime(spend["date"], format="%Y-%m-%d")
    cleaning = json.loads((FULL / "cleaning.json").read_text())
    contracts = json.loads((FULL / "contracts.json").read_text())
    have_contracts = contracts.get("status") == "run"
    W = cleaning["window"]
    wstart = date.fromisoformat(W["start"])
    factor = W["annualisation_factor"]

    # ------------------------------------------------------------ thresholds
    active, skipped = ladder_tiers(rules)
    if not active:
        raise StopRun("no numeric ladder tier found (type 'threshold' or clause 'App A*')")
    qt = quote_threshold(rules)
    nt = notice_threshold(rules)
    bands = value_bands(active, nt)
    tlist = threshold_list(rules)
    types_present = sorted({x.get("type") for x in rules["rules"]})
    thresholds = {
        "ladder_tiers": active,
        "skipped_tiers": skipped,
        "quote_threshold": qt,
        "notice_threshold": nt,
        "value_bands": bands,
        "all_bounds": tlist,
        "inclusivity_rule": ("tier T with low_inclusive L: payment 'under' if amount < T (L true) "
                             "or <= T (L false); total 'crosses' if total >= T (L true) or > T "
                             "(L false); annualised estimate 'above' a threshold uses the "
                             "'crosses' test"),
        "rule_types_in_rules_json": types_present,
        "note": ("bounds list built from rule types threshold/approver/anti-avoidance plus "
                 "clause 'App A*' rules; rules.json has no type 'approver' (approval rules use "
                 "type 'approval'), so App A approval bounds enter via the clause pattern"),
    }

    # ------------------------------------------------------------ supplier table
    named = spend[spend["supplier_norm"] != ""].copy()

    def tag_mix(g):
        t = g.groupby("tag")["net_amount"].sum().sort_values(ascending=False)
        return {k: gbp(v) for k, v in t.items()}

    sup = (named.groupby("supplier_norm")
           .agg(n_payments=("row_id", "size"), gbp_window=("net_amount", "sum"),
                supplier_raw=("supplier_raw", lambda x: x.value_counts().index[0]),
                services=("service", lambda x: sorted(set(x))))
           .reset_index())
    mixes = {k: tag_mix(g) for k, g in named.groupby("supplier_norm")}
    sup["tag_mix"] = sup["supplier_norm"].map(mixes)
    # display name from the most frequent raw spelling; masked if any spelling is
    # an individual's name (title, no trading-as marker)
    masked_norms = set(named.loc[named["supplier_raw"].map(is_masked), "supplier_norm"])
    sup["supplier_ref"] = sup["supplier_norm"].map(supplier_ref)
    sup["masked"] = sup["supplier_norm"].isin(masked_norms)
    sup["supplier_display"] = [
        f"individual supplier {ref}" if m else supplier_display(raw)
        for raw, ref, m in zip(sup["supplier_raw"], sup["supplier_ref"], sup["masked"])]
    disp = dict(zip(sup["supplier_norm"], sup["supplier_display"]))
    refs = dict(zip(sup["supplier_norm"], sup["supplier_ref"]))
    sup["primary_tag"] = sup["tag_mix"].map(lambda m: next(iter(m)))
    sup["annualised_estimate"] = sup["gbp_window"] * factor
    sup["value_band"] = sup["annualised_estimate"].map(lambda a: band_of(a, bands))
    sup = sup.sort_values(["gbp_window", "supplier_norm"], ascending=[False, True])
    rows_by_sup = {k: g for k, g in named.groupby("supplier_norm")}

    tests = {}

    # ============================================================ 1 clustering
    cl_rows, per_tier = [], {}
    for t in active:
        T, L = t["value"], t["inclusive"]
        a = spend["net_amount"]
        in_range = (a >= 0.5 * T) & a.map(lambda x: under(x, T, L))
        in_band = (a >= 0.9 * T) & a.map(lambda x: under(x, T, L))
        b = spend[in_band]
        per_tier[t["tier"]] = {
            "value": T, "inclusive": L, "rule_ids": t["rule_ids"],
            "band": f"[{0.9 * T:g}, {T:g}{')' if L else ']'}",
            "count": int(len(b)), "gbp": gbp(b["net_amount"].sum()),
            "count_in_half_to_tier_range": int(in_range.sum()),
            "share_of_half_to_tier_range": round(len(b) / in_range.sum(), 4) if in_range.sum() else None,
            "by_tag": by_tag(b.rename(columns={"net_amount": "amount"})),
        }
        for _, r in b.iterrows():
            cl_rows.append({"tier": t["tier"], "tier_value": T, "tier_inclusive": L,
                            "row_id": r["row_id"], "date": r["date"], "amount": r["net_amount"],
                            "supplier": r["supplier_raw"], "supplier_norm": r["supplier_norm"],
                            "supplier_display": disp.get(r["supplier_norm"], r["supplier_display"]),
                            "supplier_ref": r["supplier_ref"],
                            "service": r["service"], "narrative": r["narrative"], "tag": r["tag"]})
    cl = pd.DataFrame(cl_rows)
    cl.to_csv(FULL / "threshold_clustering.csv", index=False)
    top = cl.sort_values(["amount", "row_id"], ascending=[False, True]).head(TOP) if len(cl) else cl
    tests["threshold_clustering"] = {
        "status": "run",
        "parameters": {"tiers": [{k: t[k] for k in ("tier", "value", "inclusive", "rule_ids")} for t in active],
                       "band": "[0.9T, T) if inclusive else [0.9T, T]",
                       "share_denominator": "payments in [0.5T, T) (or [0.5T, T] if not inclusive)",
                       "skipped_tiers": [s["tier"] for s in skipped]},
        "counts": {"payments": int(len(cl)), "per_tier": per_tier},
        "gbp_total": gbp(cl["amount"].sum()) if len(cl) else 0.0,
        "by_tag": by_tag(cl),
        "top20": [{"row_ids": [r["row_id"]], "tier": r["tier"], "tier_value": r["tier_value"],
                   "tier_inclusive": r["tier_inclusive"], "amount": r["amount"], "date": r["date"],
                   "supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
                   "tag": r["tag"], "service": r["service"]}
                  for _, r in top.iterrows()],
        "full_list": "outputs/analytics-full/threshold_clustering.csv",
        "interpretation": ("Counts payments sitting just under a rules.json threshold; a share in "
                           "the band no higher than elsewhere in the range suggests no bunching, "
                           "and a payment in the band is an indicator to investigate, not evidence "
                           "that a threshold was relevant to it."),
    }

    # ============================================================ 2 split purchases
    sp_rows, sp_tier = [], {}
    sp_active = [t for t in active if t["value"] >= qt["value"]]
    sp_skipped = [{"tier": t["tier"], "value": t["value"], "rule_ids": t["rule_ids"],
                   "status": "skipped",
                   "reason": ("below the quote threshold: small-value groups are dominated by "
                              "routine recurring payments")} for t in active if t["value"] < qt["value"]]
    sp_skipped += [{"tier": x["tier"], "param": x["param"], "rule_ids": x["rule_ids"],
                    "status": "skipped", "reason": x["reason"]} for x in skipped]
    for t in sp_active:
        T, L = t["value"], t["inclusive"]
        sub = named[named["net_amount"].map(lambda x: under(x, T, L))]
        n_clusters = 0
        for s_norm, g in sub.groupby("supplier_norm"):
            g = g.sort_values(["d", "row_id"])
            dates = [date.fromisoformat(x) for x in g["date"]]
            n = len(g)
            i = 0
            while i < n:
                lim = dates[i] + timedelta(days=29)
                k = i
                while k < n and dates[k] <= lim:
                    k += 1
                w = g.iloc[i:k]
                tot = w["net_amount"].sum()
                if len(w) >= 2 and crosses(tot, T, L):
                    n_clusters += 1
                    tags = sorted(set(w["tag"]))
                    sp_rows.append({
                        "tier": t["tier"], "tier_value": T, "tier_inclusive": L,
                        "supplier": w["supplier_raw"].iloc[0], "supplier_norm": s_norm,
                        "supplier_display": disp[s_norm], "supplier_ref": refs[s_norm],
                        "first_date": w["date"].iloc[0], "last_date": w["date"].iloc[-1],
                        "span_days": int((w["d"].iloc[-1] - w["d"].iloc[0]).days),
                        "n_payments": len(w), "total": round(float(tot), 2),
                        "max_payment": float(w["net_amount"].max()),
                        "tag": tags[0] if len(tags) == 1 else "mixed",
                        "tags": ";".join(tags),
                        "services": ";".join(sorted(set(w["service"]))),
                        "multi_service": len(set(w["service"])) > 1,
                        "row_ids": ";".join(w["row_id"]),
                    })
                    i = k
                else:
                    i += 1
        sp_tier[t["tier"]] = n_clusters
    sp = pd.DataFrame(sp_rows)
    if len(sp):
        sp.insert(0, "cluster_id", range(1, len(sp) + 1))
    sp.to_csv(FULL / "split_purchases.csv", index=False)
    if len(sp):
        per_tier = {}
        for tier, g in sp.groupby("tier"):
            ids = set(";".join(g["row_ids"]).split(";"))
            per_tier[tier] = {"clusters": int(len(g)), "gbp": gbp(g["total"].sum()),
                              "payments": len(ids),
                              "suppliers": int(g["supplier_norm"].nunique()),
                              "max_clusters_one_supplier": int(g["supplier_norm"].value_counts().max()),
                              "multi_service_clusters": int(g["multi_service"].sum()),
                              "by_tag": by_tag(g.rename(columns={"total": "amount"}))}
        all_ids = set(";".join(sp["row_ids"]).split(";"))
        distinct_gbp = gbp(spend[spend["row_id"].isin(all_ids)]["net_amount"].sum())
        top = sp.sort_values(["total", "supplier_norm"], ascending=[False, True]).head(TOP)
    else:
        per_tier, all_ids, distinct_gbp, top = {}, set(), 0.0, sp
    tests["split_purchases"] = {
        "status": "run",
        "parameters": {
            "tiers": [{k: t[k] for k in ("tier", "value", "inclusive", "rule_ids")} for t in sp_active],
            "tier_selection": "ladder tiers at or above the quote threshold only",
            "quote_threshold": qt,
            "anti_avoidance_rule_ids": [x["rule_id"] for x in rules["rules"] if x.get("type") == "anti-avoidance"],
            "window": ("anchored: per supplier and tier, payments under T sorted by date then "
                       "row_id; anchor at earliest unused payment; take every payment dated "
                       "within 29 days of the anchor (30-day window); if >=2 payments and the "
                       "total crosses T record a cluster, mark used and resume after the window; "
                       "otherwise move the anchor to the next payment. Deterministic."),
            "supplier_norm_empty": "excluded"},
        "skipped": sp_skipped,
        "counts": {"clusters": int(len(sp)), "distinct_payments": len(all_ids),
                   "per_tier": per_tier,
                   "multi_service_clusters": int(sp["multi_service"].sum()) if len(sp) else 0},
        "gbp_total": distinct_gbp,
        "gbp_total_basis": "distinct payments in any cluster (a payment can sit in clusters at several tiers)",
        "by_tag": by_tag(sp.rename(columns={"total": "amount"})) if len(sp) else {},
        "top20": [{"cluster_id": int(r["cluster_id"]), "row_ids": r["row_ids"].split(";")[:MAX_IDS],
                   "row_ids_truncated": len(r["row_ids"].split(";")) > MAX_IDS,
                   "tier": r["tier"], "tier_value": r["tier_value"],
                   "tier_inclusive": bool(r["tier_inclusive"]),
                   "supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
                   "first_date": r["first_date"], "last_date": r["last_date"],
                   "n_payments": int(r["n_payments"]), "total": r["total"], "tag": r["tag"],
                   "multi_service": bool(r["multi_service"])} for _, r in top.iterrows()],
        "full_list": "outputs/analytics-full/split_purchases.csv",
        "interpretation": ("Potential split-purchase pattern: several payments to one supplier "
                           "within 30 days, each under a threshold, together crossing it; "
                           "recurring payments for separate individual placements to one provider "
                           "also form clusters, so a cluster is an indicator to investigate, not "
                           "evidence that one requirement was divided."),
    }

    # ============================================================ notices
    cand_rows = []
    if have_contracts:
        notices = pd.read_csv(FULL / "notices.csv", dtype=str, keep_default_na=False)
        notices["live_in_window"] = notices["live_in_window"] == "True"
        live_names = set(notices.loc[notices["live_in_window"], "supplier_norm"])
        any_names = set(notices["supplier_norm"])
        notice_names = sorted(any_names - {""})
        by_name = {k: g for k, g in notices.groupby("supplier_norm")}

        ta_rx = re.compile(r"\b(?:TRADING AS|T AS|T A|TA)\b\s+(.+)$")
        cand_cache = {}

        def candidates(s_norm):
            if s_norm in cand_cache:
                return cand_cache[s_norm]
            out = []
            m = ta_rx.search(s_norm)
            if m and m.group(1) in any_names:
                out.append((m.group(1), "trading_as", 1.0))
            if len(s_norm) >= 6:
                for nn in notice_names:
                    if len(nn) >= 6 and nn != s_norm and (nn in s_norm or s_norm in nn):
                        out.append((nn, "containment", 1.0))
            best, best_r = None, 0.0
            sm = difflib.SequenceMatcher(autojunk=False)
            sm.set_seq2(s_norm)
            for nn in notice_names:
                sm.set_seq1(nn)
                if sm.real_quick_ratio() < 0.88 or sm.quick_ratio() < 0.88:
                    continue
                r = sm.ratio()
                if r > best_r:
                    best, best_r = nn, r
            if best is not None and best_r >= 0.88:
                out.append((best, "similarity", round(best_r, 4)))
            cand_cache[s_norm] = out
            return out

        def add_cands(s_norm, s_raw, test):
            cs = candidates(s_norm)
            for nn, method, score in cs:
                for _, nrow in by_name[nn].drop_duplicates("notice_id").iterrows():
                    cand_rows.append({"test": test, "spend_name": s_raw, "spend_norm": s_norm,
                                      "spend_display": disp.get(s_norm, supplier_display(s_raw)),
                                      "spend_ref": supplier_ref(s_norm),
                                      "notice_name": nrow["supplier_name"], "notice_norm": nn,
                                      "notice_id": nrow["notice_id"],
                                      "notice_live_in_window": bool(nrow["live_in_window"]),
                                      "notice_end": nrow["end"], "method": method, "score": score})
            return len(cs) > 0

    def skipped_test(name):
        tests[name] = {"status": "skipped", "reason": "data/contracts.csv not present"}

    # ============================================================ 3 off_contract
    tested = sup[sup["annualised_estimate"].map(lambda a: above(a, nt["value"], nt["inclusive"]))].copy()
    if have_contracts:
        tested["exact_live"] = tested["supplier_norm"].isin(live_names)
        oc = tested[~tested["exact_live"]].copy()
        oc["has_candidate"] = [add_cands(n, r, "off_contract") for n, r in zip(oc["supplier_norm"], oc["supplier_raw"])]
        oc["exact_match_non_live_notice"] = oc["supplier_norm"].isin(any_names)
        out = oc.copy()
        out["row_ids"] = out["supplier_norm"].map(lambda s: ";".join(rows_by_sup[s]["row_id"]))
        out["services"] = out["services"].map(";".join)
        out["tag_mix"] = out["tag_mix"].map(json.dumps)
        out.to_csv(FULL / "off_contract.csv", index=False)
        bands_c = {b: {"count": int(len(g)), "gbp_window": gbp(g["gbp_window"].sum()),
                       "annualised_estimate": gbp(g["annualised_estimate"].sum())}
                   for b, g in oc.groupby("value_band")}
        top = oc.head(TOP)
        items = []
        for _, r in top.iterrows():
            ids, trunc = ids_for(rows_by_sup[r["supplier_norm"]])
            items.append({"supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
                          "n_payments": int(r["n_payments"]), "gbp_window": gbp(r["gbp_window"]),
                          "annualised_estimate": gbp(r["annualised_estimate"]),
                          "value_band": r["value_band"], "primary_tag": r["primary_tag"],
                          "candidate_matches": [{"notice_name": supplier_display(c[0]), "method": c[1], "score": c[2]}
                                                for c in cand_cache.get(r["supplier_norm"], [])],
                          "exact_match_non_live_notice": bool(r["exact_match_non_live_notice"]),
                          "row_ids": ids, "row_ids_truncated": trunc})
        tests["off_contract"] = {
            "status": "run",
            "parameters": {"notice_threshold": nt, "annualisation_factor": factor,
                           "measure": "supplier total in window x factor = annualised estimate",
                           "tested_population": "suppliers whose annualised estimate is above the notice threshold only",
                           "match": "exact supplier_norm among council notices live_in_window",
                           "companies_house": "not used: spend data has no company number"},
            "counts": {"suppliers_tested": int(len(tested)),
                       "suppliers_exact_live_match": int(tested["exact_live"].sum()),
                       "suppliers_no_matching_notice": int(len(oc)),
                       "of_which_with_candidate": int(oc["has_candidate"].sum()),
                       "of_which_exact_match_to_non_live_notice": int(oc["exact_match_non_live_notice"].sum()),
                       "by_value_band": bands_c},
            "gbp_total": gbp(oc["gbp_window"].sum()),
            "annualised_estimate_total": gbp(oc["annualised_estimate"].sum()),
            "by_tag": by_tag(oc.rename(columns={"primary_tag": "tg", "gbp_window": "amount"}), "tg"),
            "by_tag_basis": "supplier's primary tag (largest £ in window); £ in window",
            "top20": items,
            "full_list": "outputs/analytics-full/off_contract.csv",
            "interpretation": ("No matching notice found in the export; a contract may exist under "
                               "a framework, another name or another platform. Only suppliers above "
                               "the notice threshold are tested, so this result says nothing about "
                               "smaller suppliers."),
        }
    else:
        skipped_test("off_contract")

    # ============================================================ 4 duplicates
    nd = named.copy()
    nd["pence"] = (nd["net_amount"] * 100).round().astype("int64")
    sets = []
    for (s_norm, p), g in nd.groupby(["supplier_norm", "pence"]):
        if len(g) < 2:
            continue
        g = g.sort_values(["d", "row_id"])
        cur = [g.iloc[0]]
        for j in range(1, len(g)):
            r = g.iloc[j]
            if (r["d"] - cur[-1]["d"]).days < 7:
                cur.append(r)
            else:
                if len(cur) >= 2:
                    sets.append(cur)
                cur = [r]
        if len(cur) >= 2:
            sets.append(cur)
    dup_rows = []
    for k, st in enumerate(sets, 1):
        amt = float(st[0]["net_amount"])
        tags = sorted({r["tag"] for r in st})
        dup_rows.append({"set_id": k, "supplier": st[0]["supplier_raw"], "supplier_norm": st[0]["supplier_norm"],
                         "supplier_display": disp[st[0]["supplier_norm"]],
                         "supplier_ref": refs[st[0]["supplier_norm"]],
                         "amount": amt, "n_rows": len(st), "set_total": round(amt * len(st), 2),
                         "extra_gbp": round(amt * (len(st) - 1), 2),
                         "first_date": st[0]["date"], "last_date": st[-1]["date"],
                         "max_gap_days": max((st[i + 1]["d"] - st[i]["d"]).days for i in range(len(st) - 1)),
                         "span_days": int((st[-1]["d"] - st[0]["d"]).days),
                         "tag": tags[0] if len(tags) == 1 else "mixed",
                         "services": ";".join(sorted({r["service"] for r in st})),
                         "row_ids": ";".join(r["row_id"] for r in st)})
    dp = pd.DataFrame(dup_rows)
    dp.to_csv(FULL / "duplicates.csv", index=False)
    top = dp.sort_values(["extra_gbp", "set_id"], ascending=[False, True]).head(TOP) if len(dp) else dp
    if len(dp):
        dp_same = dp[dp["span_days"] == 0]
        dp_multi = dp[dp["span_days"] > 0]
    else:
        dp_same = dp_multi = dp

    def dsum(d):
        return {"sets": int(len(d)), "rows": int(d["n_rows"].sum()) if len(d) else 0,
                "extra_gbp": gbp(d["extra_gbp"].sum()) if len(d) else 0.0,
                "by_tag": by_tag(d.assign(amount=d["extra_gbp"])) if len(d) else {}}
    tests["duplicates"] = {
        "status": "run",
        "parameters": {"match": "same supplier_norm, identical net amount to the penny",
                       "day_gap": "consecutive payments 0-6 days apart (< 7 days); exactly 7 days "
                                  "apart is not flagged so weekly payment cycles are excluded",
                       "grouping": "transitive: a chain of gaps < 7 days forms one set",
                       "supplier_norm_empty": "excluded"},
        "counts": {"sets": int(len(dp)), "rows": int(dp["n_rows"].sum()) if len(dp) else 0,
                   "same_day": dsum(dp_same),
                   "across_days_1_to_6": dsum(dp_multi)},
        "gbp_total": gbp(dp["extra_gbp"].sum()) if len(dp) else 0.0,
        "gbp_total_basis": "extra payments: set total minus one payment",
        "by_tag": by_tag(dp.rename(columns={"extra_gbp": "amt"}).assign(amount=lambda x: x["amt"])) if len(dp) else {},
        "top20": [{"set_id": int(r["set_id"]), "row_ids": r["row_ids"].split(";")[:MAX_IDS],
                   "row_ids_truncated": len(r["row_ids"].split(";")) > MAX_IDS,
                   "supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
                   "amount": r["amount"], "same_day": bool(r["span_days"] == 0),
                   "n_rows": int(r["n_rows"]), "extra_gbp": r["extra_gbp"],
                   "first_date": r["first_date"], "last_date": r["last_date"],
                   "max_gap_days": int(r["max_gap_days"]), "tag": r["tag"]} for _, r in top.iterrows()],
        "full_list": "outputs/analytics-full/duplicates.csv",
        "interpretation": ("Identical amounts to one supplier within a week are a potential "
                           "duplicate-payment indicator; identical amounts paid to one provider for "
                           "separate individuals (e.g. care placements at a standard rate) also "
                           "form sets, so placement results need case-level checking before being "
                           "read as possible duplicates."),
    }

    # ============================================================ 5 expired_notice_spend
    if have_contracts:
        matched = sup[sup["supplier_norm"].isin(any_names)].copy()

        def all_ended(s):
            g = by_name[s].drop_duplicates("notice_id")
            ends = g["end"].tolist()
            return all(e != "" and date.fromisoformat(e) < wstart for e in ends)
        matched["all_ended"] = matched["supplier_norm"].map(all_ended)
        ex = matched[matched["all_ended"]].copy()
        unmatched = sup[~sup["supplier_norm"].isin(any_names)]
        n_cand5 = sum(add_cands(n, r, "expired_notice_spend")
                      for n, r in zip(unmatched["supplier_norm"], unmatched["supplier_raw"]))

        def notice_info(s):
            g = by_name[s].drop_duplicates("notice_id")
            return [{"notice_id": r["notice_id"], "start": r["start"], "end": r["end"]}
                    for _, r in g.iterrows()]
        ex["notices"] = ex["supplier_norm"].map(notice_info)
        ex["latest_end"] = ex["notices"].map(lambda ns: max(n["end"] for n in ns))
        o = ex.copy()
        o["notices"] = o["notices"].map(json.dumps)
        o["services"] = o["services"].map(";".join)
        o["tag_mix"] = o["tag_mix"].map(json.dumps)
        o["row_ids"] = o["supplier_norm"].map(lambda s: ";".join(rows_by_sup[s]["row_id"]))
        o.to_csv(FULL / "expired_notice_spend.csv", index=False)
        items = []
        for _, r in ex.head(TOP).iterrows():
            ids, trunc = ids_for(rows_by_sup[r["supplier_norm"]])
            items.append({"supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
                          "n_payments": int(r["n_payments"]), "gbp_window": gbp(r["gbp_window"]),
                          "annualised_estimate": gbp(r["annualised_estimate"]),
                          "value_band": r["value_band"], "primary_tag": r["primary_tag"],
                          "notices": r["notices"], "latest_end": r["latest_end"],
                          "row_ids": ids, "row_ids_truncated": trunc})
        tests["expired_notice_spend"] = {
            "status": "run",
            "parameters": {"window_start": W["start"],
                           "condition": "supplier paid in window; every exact-matching council notice has a Contract end date before window start",
                           "match": "exact supplier_norm among all council notices",
                           "appendix_c_row": "D (extension needs S151 Officer approval)"},
            "counts": {"suppliers_with_exact_notice": int(len(matched)),
                       "suppliers_flagged": int(len(ex)),
                       "flagged_above_notice_threshold": int(ex["annualised_estimate"].map(lambda a: above(a, nt["value"], nt["inclusive"])).sum()),
                       "unmatched_suppliers_with_candidate": int(n_cand5)},
            "gbp_total": gbp(ex["gbp_window"].sum()),
            "by_tag": by_tag(ex.rename(columns={"primary_tag": "tg", "gbp_window": "amount"}), "tg"),
            "by_tag_basis": "supplier's primary tag (largest £ in window); £ in window",
            "top20": items,
            "full_list": "outputs/analytics-full/expired_notice_spend.csv",
            "interpretation": ("Spend after the last published notice ended; an approved extension "
                               "or a newer, unpublished contract may exist."),
        }
    else:
        skipped_test("expired_notice_spend")

    # ============================================================ 6 spend_vs_award
    if have_contracts:
        live = notices[notices["live_in_window"]]
        live_by_name = {k: g for k, g in live.groupby("supplier_norm")}
        excl = {"several_live_notices": 0, "multi_supplier_notice": 0,
                "awarded_value_zero_or_blank": 0, "contract_years_le_0_or_date_missing": 0}
        sva = []
        for _, r in sup[sup["supplier_norm"].isin(live_names)].iterrows():
            g = live_by_name[r["supplier_norm"]].drop_duplicates("notice_id")
            if len(g) > 1:
                excl["several_live_notices"] += 1
                continue
            n = g.iloc[0]
            if int(n["n_suppliers_on_notice"]) != 1:
                excl["multi_supplier_notice"] += 1
                continue
            try:
                av = float(str(n["awarded_value"]).replace(",", ""))
            except ValueError:
                av = 0.0
            if not av > 0:
                excl["awarded_value_zero_or_blank"] += 1
                continue
            if n["start"] == "" or n["end"] == "":
                excl["contract_years_le_0_or_date_missing"] += 1
                continue
            yrs = (date.fromisoformat(n["end"]) - date.fromisoformat(n["start"])).days / 365.25
            if yrs <= 0:
                excl["contract_years_le_0_or_date_missing"] += 1
                continue
            annual_award = av / yrs
            ratio = r["annualised_estimate"] / annual_award
            sva.append({"supplier": r["supplier_raw"], "supplier_norm": r["supplier_norm"],
                        "supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
                        "notice_id": n["notice_id"], "awarded_value": av, "start": n["start"],
                        "end": n["end"], "contract_years": round(yrs, 4),
                        "annual_award": round(annual_award, 2),
                        "gbp_window": gbp(r["gbp_window"]),
                        "annualised_estimate": gbp(r["annualised_estimate"]),
                        "ratio": round(ratio, 4), "flag": ratio >= 1.25,
                        "primary_tag": r["primary_tag"], "value_band": r["value_band"]})
        sv = pd.DataFrame(sva)
        fl = sv[sv["flag"]].sort_values(["gbp_window", "supplier_norm"], ascending=[False, True]) if len(sv) else sv
        if len(sv):
            sv["row_ids"] = sv["supplier_norm"].map(lambda s: ";".join(rows_by_sup[s]["row_id"]))
        sv.to_csv(FULL / "spend_vs_award.csv", index=False)
        items = []
        for _, r in fl.head(TOP).iterrows():
            ids, trunc = ids_for(rows_by_sup[r["supplier_norm"]])
            d = {k: r[k] for k in ("supplier_display", "supplier_ref", "notice_id", "awarded_value", "start",
                                   "end", "contract_years", "annual_award", "gbp_window",
                                   "annualised_estimate", "ratio", "primary_tag", "value_band")}
            d.update({"row_ids": ids, "row_ids_truncated": trunc})
            items.append(d)
        tests["spend_vs_award"] = {
            "status": "run",
            "parameters": {"eligible": "exact match to exactly one live notice with one supplier block and Awarded Value > 0",
                           "contract_years": "(end - start).days / 365.25",
                           "ratio": "annualised estimate / (Awarded Value / contract_years)",
                           "flag": "ratio >= 1.25", "annualisation_factor": factor,
                           "appendix_c_row": "E (variation approval)"},
            "counts": {"suppliers_assessed": int(len(sv)), "suppliers_flagged": int(len(fl)),
                       "excluded": excl},
            "gbp_total": gbp(fl["gbp_window"].sum()) if len(fl) else 0.0,
            "by_tag": by_tag(fl.rename(columns={"primary_tag": "tg", "gbp_window": "amount"}), "tg") if len(fl) else {},
            "top20": items,
            "full_list": "outputs/analytics-full/spend_vs_award.csv",
            "interpretation": ("Spend running above the published award rate is an indicator to "
                               "check for an approved variation; award values may be estimates or "
                               "maxima."),
        }
    else:
        skipped_test("spend_vs_award")

    # ============================================================ 7 high_value_suppliers
    hv = sup[sup["annualised_estimate"].map(lambda a: above(a, qt["value"], qt["inclusive"]))].copy()
    if have_contracts:
        def nm(s, raw):
            if s in live_names:
                return "exact"
            return "candidate_only" if add_cands(s, raw, "high_value_suppliers") else "none"
        hv["notice_match"] = [nm(s, r) for s, r in zip(hv["supplier_norm"], hv["supplier_raw"])]
        hv["exact_match_non_live_notice"] = hv["supplier_norm"].isin(any_names) & ~hv["supplier_norm"].isin(live_names)
    hv_band = {b: {"count": int(len(g)), "gbp_window": gbp(g["gbp_window"].sum())}
               for b, g in hv.groupby("value_band")}
    o = hv.copy()
    o["services"] = o["services"].map(";".join)
    o["tag_mix"] = o["tag_mix"].map(json.dumps)
    o.to_csv(FULL / "high_value_suppliers.csv", index=False)
    items = []
    for _, r in hv.head(TOP).iterrows():
        ids, trunc = ids_for(rows_by_sup[r["supplier_norm"]])
        d = {"supplier_display": r["supplier_display"], "supplier_ref": r["supplier_ref"],
             "n_payments": int(r["n_payments"]), "gbp_window": gbp(r["gbp_window"]),
             "annualised_estimate": gbp(r["annualised_estimate"]), "value_band": r["value_band"],
             "tag_mix": r["tag_mix"], "services": r["services"]}
        if have_contracts:
            d["notice_match"] = r["notice_match"]
        d.update({"row_ids": ids, "row_ids_truncated": trunc})
        items.append(d)
    counts7 = {"suppliers": int(len(hv)), "by_value_band": hv_band}
    if have_contracts:
        counts7["by_notice_match"] = hv["notice_match"].value_counts().to_dict()
    tests["high_value_suppliers"] = {
        "status": "run",
        "parameters": {"quote_threshold": qt, "annualisation_factor": factor,
                       "condition": ("annualised estimate at or above the quote threshold using its "
                                     "inclusive flag: >= if inclusive, > if not"),
                       "notice_match": ("exact = exact supplier_norm among live council notices; "
                                        "candidate_only = no exact live match but a name candidate "
                                        "among all council notices; none = neither")
                       if have_contracts else "not assessed (contracts.csv absent)"},
        "counts": counts7,
        "gbp_total": gbp(hv["gbp_window"].sum()),
        "annualised_estimate_total": gbp(hv["annualised_estimate"].sum()),
        "by_tag": by_tag(hv.rename(columns={"primary_tag": "tg", "gbp_window": "amount"}), "tg"),
        "by_tag_basis": "supplier's primary tag (largest £ in window); £ in window",
        "top20": items,
        "full_list": "outputs/analytics-full/high_value_suppliers.csv",
        "interpretation": ("Population of suppliers whose annualised estimate is at or above the quote "
                           "threshold, for which contract evidence can be requested; being on the "
                           "list is not itself an indicator of any issue."),
    }

    # ------------------------------------------------------------ overlap between tests
    sets_by_test = {"high_value_suppliers": set(hv["supplier_norm"])}
    if have_contracts:
        sets_by_test["off_contract"] = set(oc["supplier_norm"])
        sets_by_test["expired_notice_spend"] = set(ex["supplier_norm"])
        sets_by_test["spend_vs_award"] = set(fl["supplier_norm"]) if len(fl) else set()
    order = ["off_contract", "expired_notice_spend", "spend_vs_award", "high_value_suppliers"]
    present = [k for k in order if k in sets_by_test]
    overlap = {
        "note": ("Tests are not mutually exclusive: one supplier or payment can appear in several; "
                 "test totals must not be added together."),
        "basis": "suppliers (exact supplier_norm) flagged or listed by each supplier-level notice-based test",
        "suppliers_per_test": {k: len(sets_by_test[k]) for k in present},
        "pairs": [{"tests": [a_, b_], "suppliers_in_both": len(sets_by_test[a_] & sets_by_test[b_])}
                  for a_, b_ in combinations(present, 2)],
    }
    if not have_contracts:
        overlap["status"] = "notice-based tests skipped: data/contracts.csv not present"

    # ------------------------------------------------------------ individuals' names
    names_out = {
        "rule": ("supplier_display: trading name after a T/A, T/AS, TA or TRADING AS marker; "
                 "'individual supplier <supplier_ref>' for a name starting with MR, MRS, MS, MISS, "
                 "DR or MX and no trading-as marker; otherwise the name as published. supplier_ref "
                 "is a stable short hash of supplier_norm. Raw and normalised names stay in the "
                 "analytics-full/ files."),
        "masked_suppliers": int(sup["masked"].sum()),
        "trading_as_display_suppliers": int(sup["supplier_raw"].map(lambda x: trading_name(x) is not None).sum()),
        "masked_in_tests": {k: int(len(v & set(sup.loc[sup["masked"], "supplier_norm"])))
                            for k, v in sets_by_test.items()},
    }

    # ------------------------------------------------------------ candidates file
    cdf = pd.DataFrame(cand_rows, columns=["test", "spend_name", "spend_norm", "spend_display",
                                           "spend_ref", "notice_name",
                                           "notice_norm", "notice_id", "notice_live_in_window",
                                           "notice_end", "method", "score"])
    cdf.to_csv(FULL / "name_match_candidates.csv", index=False)
    cand_counts = {}
    for tname in ("off_contract", "expired_notice_spend", "high_value_suppliers"):
        g = cdf[cdf["test"] == tname]
        cand_counts[tname] = {"spend_names_with_candidate": int(g["spend_norm"].nunique()),
                              "candidate_rows": int(len(g))}
        if tname in tests and tests[tname]["status"] == "run":
            tests[tname]["candidate_matches"] = {
                **cand_counts[tname], "file": "outputs/analytics-full/name_match_candidates.csv",
                "note": "candidates are never counted as matches; the auditor confirms or rejects each"}

    # ------------------------------------------------------------ inputs
    inputs = {"rules.json": {"path": "outputs/rules.json", "sha256": sha256(RULES),
                             "rules": len(rules["rules"]), "excluded": len(rules.get("excluded", []))},
              "spend": [{"path": f"data/spend/{f['file']}", "sha256": f["sha256"], "rows": f["rows"],
                         "header_row": f["header_row"]} for f in cleaning["files"]]}
    if have_contracts:
        inputs["contracts.csv"] = {"path": "data/contracts.csv", "sha256": contracts["sha256"],
                                   "rows": contracts["raw_rows"]}
    else:
        inputs["contracts.csv"] = {"status": "absent"}

    caveats = [
        "Net amounts exclude VAT, matching the Appendix B bands ('Total Value exclusive of VAT'); clause 6.15 counts VAT in Total Contract Value (rules.json notes), so a VAT-inclusive reading would move some items across thresholds.",
        f"Annualised figures are an annualised estimate: {W['n_months']}-month total x {factor:g}; seasonal or one-off spend distorts them.",
        "Spend data only lists payments of £500 or more, so smaller payments are invisible to the clustering and split-purchase tests.",
        "Payment value is not contract value: one contract can be paid in many instalments and one payment can cover several contracts.",
        f"Rows with a redacted supplier ({cleaning['excluded_by_reason'].get('redacted_supplier', {}).get('rows', 0)}) cannot be tested and are excluded.",
        "Notice matching is by exact normalised supplier name only; the spend data has no Companies House number, so that join is not possible. Name candidates are listed for the auditor and never counted as matches.",
        "Awarded Value of 0 is common (frameworks, multi-lot) and does not mean there is no contract.",
        "Contracts Finder publishes contracts above about £25k; smaller suppliers will legitimately have no notice and are never tested for off-contract spend.",
        "Procurement Legislation threshold tiers have no value in rules.json and were skipped: " + ", ".join(s["param"] for s in skipped) + ".",
        "rules.json notes record boundary gaps (e.g. a contract of exactly £500,000 falls in no Appendix B band); bands here follow the rules' low_inclusive flags.",
        "Tests overlap (e.g. every off_contract supplier is also in high_value_suppliers; a supplier whose only notices have ended can be in both off_contract and expired_notice_spend), so test totals must not be added together; see tests_overlap for per-pair counts.",
        "Suppliers whose name starts with a personal title are shown as 'individual supplier <ref>'; the raw names are in the analytics-full/ files for tracing.",
        "All results are indicators to investigate, not findings.",
    ]
    if have_contracts and contracts.get("coverage_warning"):
        caveats.insert(0, contracts["coverage_warning"])

    clean_out = {k: cleaning[k] for k in ("rows_read", "rows_kept", "gbp_read", "gbp_kept",
                                          "excluded_by_reason", "kept_by_tag",
                                          "public_body_name_rows_kept_as_grant",
                                          "public_body_names_distinct", "public_body_names_file",
                                          "kept_no_category", "unmapped_narratives",
                                          "unmapped_services", "amount_checks",
                                          "date_anomalies", "extra_columns",
                                          "narrative_tag_crosstab_file")}
    clean_out["exclusions_file"] = "outputs/analytics-full/exclusions.csv"
    clean_out["header_rows"] = {f["file"]: f["header_row"] for f in cleaning["files"]}

    contracts_out = contracts if have_contracts else {"status": "skipped", "reason": contracts.get("reason")}

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inputs": inputs,
        "window": W,
        "parameters": {"thresholds": thresholds},
        "cleaning": clean_out,
        "contracts": contracts_out,
        "tests": tests,
        "tests_overlap": overlap,
        "supplier_names": names_out,
        "caveats": caveats,
        "self_check": {"status": "pending: run scripts/self_check.py"},
    }
    (OUT / "analytics.json").write_text(json.dumps(result, indent=2, default=str))

    # ------------------------------------------------------------ print aggregates
    print("ladder tiers:", [(t["tier"], t["value"], t["inclusive"]) for t in active])
    print("skipped tiers:", [s["param"] for s in skipped])
    print("quote:", qt["value"], qt["rule_ids"], "notice:", nt["value"], nt["rule_ids"])
    print("bands:", [b["label"] for b in bands])
    for k, v in tests.items():
        if v["status"] != "run":
            print(f"{k}: skipped"); continue
        bt = v.get("by_tag") or {}
        lead = max(bt.items(), key=lambda kv: kv[1]["gbp"])[0] if bt else None
        c = {kk: vv for kk, vv in v["counts"].items() if not isinstance(vv, dict)}
        print(f"{k}: counts={c} gbp={v['gbp_total']} lead_tag={lead}")
    print("candidates:", cand_counts)
    print("overlap:", overlap["pairs"])
    print("masked suppliers:", names_out["masked_suppliers"], "in tests:", names_out["masked_in_tests"])


if __name__ == "__main__":
    try:
        main()
    except StopRun as e:
        print(f"STOP: {e}", file=sys.stderr)
        sys.exit(2)
