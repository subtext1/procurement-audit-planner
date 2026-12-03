"""Fixture test for build_pack.py: two risks, run through the real build_register.py.

Usage: .venv/bin/python .claude/skills/audit-program/tests/test_build_pack.py
Builds a throwaway outputs dir in a temp folder; never touches outputs/.
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
PACK = SKILLS / "audit-program" / "build_pack.py"
REGISTER = SKILLS / "risk-assessment" / "build_register.py"
PY = sys.executable

RULES = {"rules": [
    {"rule_id": "CPR-01", "clause": "5.2", "type": "threshold", "required_action": "obtain three written quotations",
     "approver": "head of service", "verbatim_quote": "q"},
    {"rule_id": "CPR-02", "clause": "3.1", "type": "anti-avoidance", "required_action": "do not split a requirement",
     "approver": None, "verbatim_quote": "q"},
    {"rule_id": "CPR-03", "clause": "9.1", "type": "approval", "required_action": "award approved by the Executive",
     "approver": "Executive", "verbatim_quote": "q"},
    {"rule_id": "CPR-04", "clause": "11.2", "type": "record", "required_action": "keep invoices and receipts",
     "approver": None, "verbatim_quote": "q"},
], "excluded": []}

ANALYTICS = {
    "window": {"start": "2026-05-01", "end": "2026-07-31", "annualisation_label": "annualised estimate"},
    "tests": {
        "split_purchases": {"status": "run", "counts": {"clusters": 3},
                            "by_tag": {"general_procurement": {"count": 2, "gbp": 30500.0}, "placement": {"count": 1, "gbp": 9000.0}}},
        "duplicates": {"status": "run", "counts": {"sets": 1},
                       "by_tag": {"general_procurement": {"count": 1, "gbp": 1300.0}}},
    },
}


def risk(rid, title, rules, test, rule_cite):
    p = f"$.tests.{test}.by_tag.general_procurement.count"
    return {"risk_id": rid, "title": title, "rule_ids": rules,
            "statement": f"Risk indicator to investigate [rule:{rule_cite}].",
            "likelihood": {"criterion": "L3", "base": 3, "evidence": [p],
                           "justification": f"Items flagged outside routine contexts [metric:{p}].", "uplift": {"applied": False}},
            "impact": {"score": 3, "basis": "compliance", "financial_metric": None,
                       "justification": f"Route set by the rules [rule:{rule_cite}]."},
            "evidence": f"{{{{{p}}}}} flagged [metric:{p}].", "proposed_focus": "Test a targeted sample."}


RATINGS = {"generated_at": "2026-12-03T00:00:00", "revision": None, "risks": [
    risk("R-01", "Split purchases", ["CPR-01", "CPR-02"], "split_purchases", "CPR-02"),
    risk("R-02", "Potential duplicate payments", ["CPR-04"], "duplicates", "CPR-04"),
]}

SPEND_COLS = "row_id,file,sheet_row,service,category,narrative,date,net_amount,supplier_raw,supplier_norm,tag"
SPEND = [
    "P1!3,P1.xlsx,3,Environment,Supplies,Works,2026-05-02,9800.0,Alpha Ltd,ALPHA,general_procurement",
    "P1!4,P1.xlsx,4,Environment,Supplies,Works,2026-05-20,9700.0,Alpha Ltd,ALPHA,general_procurement",
    "P1!5,P1.xlsx,5,Housing,Supplies,Works,2026-06-01,5500.0,Beta Ltd,BETA,general_procurement",
    "P1!6,P1.xlsx,6,Housing,Supplies,Works,2026-06-15,5500.0,Beta Ltd,BETA,general_procurement",
    "P1!7,P1.xlsx,7,Adult Social Care,Care,Placement,2026-06-03,4500.0,Gamma,GAMMA,placement",
    "P1!8,P1.xlsx,8,Adult Social Care,Care,Placement,2026-06-20,4500.0,Gamma,GAMMA,placement",
    "P1!9,P1.xlsx,9,Environment,Supplies,Parts,2026-07-01,650.0,Delta Ltd,DELTA,general_procurement",
    "P1!10,P1.xlsx,10,Environment,Supplies,Parts,2026-07-03,650.0,Delta Ltd,DELTA,general_procurement",
]
SPLITS = ["cluster_id,tier_value,total,tag,row_ids",
          "1,10000,19500.0,general_procurement,P1!3;P1!4",
          "2,10000,11000.0,general_procurement,P1!5;P1!6",
          "3,10000,9000.0,placement,P1!7;P1!8"]
DUPS = ["set_id,amount,n_rows,tag,row_ids", "1,650.0,2,general_procurement,P1!9;P1!10"]

PLAN = {
    "generated_at": "2026-12-03T00:00:00", "register_version": "Revision 1",
    "memo": {"objective": "Plan tests of the purchasing controls behind the approved risk indicators.",
             "background": "The register flagged split-purchase clusters [metric:$.tests.split_purchases.by_tag.general_procurement.count].",
             "approach": "Targeted samples of flagged items, traced to source documents.",
             "limitations": "Indicators only; {{$.tests.duplicates.counts.sets}} duplicate set(s) may be legitimate."},
    "risks": [
        {"risk_id": "R-01",
         "controls": [{"control_id": "C-01-1", "description": "Requirements are aggregated before the route is chosen [rule:CPR-02] [rule:CPR-01]"}],
         "tests": [{"test_id": "T-01-1", "control_ids": ["C-01-1"],
                    "step": "Obtain the orders for each cluster and confirm whether they form one requirement [rule:CPR-02]",
                    "sample": {"kind": "data", "source": "split_purchases.csv",
                               "filter": [{"column": "tag", "op": "ne", "value": "placement"}],
                               "sort": [{"column": "total", "order": "desc"}], "method": "top",
                               "rationale": "highest combined value first; routine placements left out"},
                    "pbc": ["Purchase orders and quotations for sampled payments"]}]},
        {"risk_id": "R-02",
         "controls": [{"control_id": "C-02-1", "description": "Invoices are checked for duplicates before payment [rule:CPR-04]"}],
         "tests": [{"test_id": "T-02-1", "control_ids": ["C-02-1"],
                    "step": "Compare invoice numbers and dates within each set [metric:$.tests.duplicates.by_tag.general_procurement.count]",
                    "sample": {"kind": "data", "source": "duplicates.csv", "filter": [],
                               "sort": [{"column": "amount", "order": "desc"}], "method": "systematic",
                               "rationale": "spread across the flagged sets"},
                    "pbc": ["Invoices for sampled payments", "Purchase orders and quotations for sampled payments"]}]},
    ],
    "rules_not_tested": [{"rule_id": "CPR-03", "reason": "No approved risk rests on Executive award approval."}],
}


def run(script, d, *extra):
    p = subprocess.run([PY, str(script), "--dir", str(d), *extra], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def set_decisions(d, decisions):
    p = d / "auditor-comments.md"
    out = []
    for line in p.read_text().splitlines():
        for rid, dec in decisions.items():
            if line.startswith(f"| {rid} |"):
                cells = line.split("|")
                cells[-3] = f" {dec} "
                line = "|".join(cells)
        out.append(line)
    p.write_text("\n".join(out) + "\n")


def make_base(root):
    d = root / "base"
    (d / "analytics-full").mkdir(parents=True)
    for name, doc in (("rules.json", RULES), ("analytics.json", ANALYTICS), ("history.json", {}), ("risk-ratings.json", RATINGS)):
        (d / name).write_text(json.dumps(doc))
    (d / "analytics-full" / "spend_clean.csv").write_text("\n".join([SPEND_COLS] + SPEND) + "\n")
    (d / "analytics-full" / "split_purchases.csv").write_text("\n".join(SPLITS) + "\n")
    (d / "analytics-full" / "duplicates.csv").write_text("\n".join(DUPS) + "\n")
    rc, out = run(REGISTER, d)
    assert rc == 0, out
    return d


def case(root, name, base, plan=None, mutate=None):
    d = root / name
    shutil.copytree(base, d)
    if plan is not None:
        (d / "audit-plan.json").write_text(json.dumps(plan))
    if mutate:
        mutate(d)
    return d


results = []


def check(name, ok, out):
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        print("      " + out.replace("\n", "\n      "))


def main():
    root = Path(tempfile.mkdtemp(prefix="build_pack_fixture_"))
    try:
        draft = make_base(root)

        # gate: a draft register is not a revision (and both risks are undecided)
        rc, out = run(PACK, draft, "--gate")
        check("gate fails on a draft register", rc == 1 and "not a revision" in out and "R-01: undecided" in out, out)

        # make the revision: auditor approves both, risk-assessor re-run
        base = case(root, "revision", draft)
        set_decisions(base, {"R-01": "approve", "R-02": "approve"})
        r = json.loads((base / "risk-ratings.json").read_text())
        r["revision"] = {"number": 1, "changes": []}
        (base / "risk-ratings.json").write_text(json.dumps(r))
        rc, out = run(REGISTER, base)
        assert rc == 0 and "Revision 1" in out, out

        rc, out = run(PACK, base, "--gate")
        check("gate opens on Revision 1 with both risks approved", rc == 0 and "R-01, R-02" in out, out)

        d = case(root, "undecided", base, mutate=lambda d: set_decisions(d, {"R-02": ""}))
        rc, out = run(PACK, d, "--gate")
        check("gate fails on an undecided risk", rc == 1 and "R-02: undecided" in out, out)

        # valid plan builds
        d = case(root, "valid", base, PLAN)
        rc, out = run(PACK, d)
        s1 = (d / "samples" / "T-01-1.csv").read_text() if rc == 0 else ""
        ok = (rc == 0 and all((d / f).is_file() for f in ("planning-memo.md", "risk-control-matrix.md", "audit-program.md",
                                                          "pack-figures.json", "samples/T-02-1.csv"))
              and s1.count("\n") == 5  # header + 2 clusters × 2 payments; placement cluster filtered out
              and "P1!7" not in s1
              and (d / "audit-program.md").read_text().rstrip().splitlines()[-1].startswith("| PBC-02 |"))
        check("valid two-risk plan builds; placement filtered; PBC list last and de-duplicated", ok, out)
        check("first build is v1", "PACK BUILT v1 " in out
              and (d / "audit-program.md").read_text().startswith("# Procurement audit: audit programme (v1)"), out)
        rc2, out2 = run(PACK, d)
        check("sampling is deterministic across runs", rc2 == 0 and (d / "samples" / "T-01-1.csv").read_text() == s1, "")
        check("identical rebuild keeps v1", "PACK BUILT v1 (nothing changed" in out2, out2)
        p = copy.deepcopy(PLAN); p["memo"]["objective"] = "Plan targeted tests of the purchasing controls."
        (d / "audit-plan.json").write_text(json.dumps(p))
        bad = copy.deepcopy(p); bad["rules_not_tested"] = []
        (d / "audit-plan.json").write_text(json.dumps(bad))
        rc3, _ = run(PACK, d)
        (d / "audit-plan.json").write_text(json.dumps(p))
        rc4, out4 = run(PACK, d)
        st = json.loads((d / ".pack-state.json").read_text())
        pf = json.loads((d / "pack-figures.json").read_text())
        check("changed plan → v2; a failed build in between uses no number",
              rc3 == 1 and "PACK BUILT v2 " in out4 and [b["pack_version"] for b in st["builds"]] == [1, 2]
              and pf["pack_version"] == 2 and "samples/T-01-1.csv" in pf["files"]
              and "(v2)" in (d / "planning-memo.md").read_text().splitlines()[0], out4)
        figs = json.loads((d / "pack-figures.json").read_text()) if rc == 0 else {}
        ids = {f["id"]: f["value"] for f in figs.get("computed", [])}
        check("pack-figures records computed figures and filled placeholders",
              ids.get("T-01-1.transactions") == 4 and ids.get("R-01.score") == 9 and ids.get("T-01-1.sample_size") == 10
              and "$.tests.duplicates.counts.sets" in figs.get("analytics_placeholders", {}), json.dumps(ids))

        # the three required failures
        p = copy.deepcopy(PLAN); p["risks"] = [x for x in p["risks"] if x["risk_id"] != "R-02"]
        p["rules_not_tested"].append({"rule_id": "CPR-04", "reason": "Not planned."})
        d = case(root, "missing_risk", base, p)
        rc, out = run(PACK, d)
        check("fails on a missing approved risk", rc == 1 and "R-02: approved by the auditor but missing" in out
              and not (d / "planning-memo.md").exists(), out)

        p = copy.deepcopy(PLAN); p["risks"][0]["controls"][0]["description"] = "Requirements are aggregated before the route is chosen"
        p["rules_not_tested"].append({"rule_id": "CPR-01", "reason": "Covered through the anti-splitting rule."})
        d = case(root, "uncited_control", base, p)
        rc, out = run(PACK, d)
        check("fails on a control that cites no rule", rc == 1 and "C-01-1: cites no [rule:...]" in out, out)

        p = copy.deepcopy(PLAN); p["rules_not_tested"] = []
        d = case(root, "unaccounted_rule", base, p)
        rc, out = run(PACK, d)
        check("fails on a rule neither cited nor listed as not tested",
              rc == 1 and "CPR-03: not cited by an approved risk, a control or a test, and not in rules_not_tested" in out, out)

        # extra guards
        p = copy.deepcopy(PLAN); p["risks"][1]["tests"] = []
        d = case(root, "untested_control", base, p)
        rc, out = run(PACK, d)
        check("fails on a control with no test", rc == 1 and "C-02-1: no test step tests this control" in out, out)

        d = case(root, "ghost_txn", base, PLAN, mutate=lambda d: (d / "analytics-full" / "duplicates.csv").write_text(
            "set_id,amount,n_rows,tag,row_ids\n1,650.0,2,general_procurement,P1!9;P1!99\n"))
        rc, out = run(PACK, d)
        check("fails when a sampled transaction is not in spend_clean.csv", rc == 1 and "not in spend_clean.csv" in out, out)

        p = copy.deepcopy(PLAN); p["risks"][1]["tests"][0]["sample"]["rows_per_item"] = 1
        d = case(root, "rows_per_item", base, p)
        rc, out = run(PACK, d)
        tx = (d / "samples" / "T-02-1.csv").read_text().strip().splitlines() if rc == 0 else []
        check("rows_per_item keeps the largest payments of each item", rc == 0 and len(tx) == 2, out)

        p = copy.deepcopy(PLAN); p["memo"]["approach"] = "Sample 25 items and look for fraud."
        d = case(root, "language", base, p)
        rc, out = run(PACK, d)
        check("fails on a typed figure and non-indicator word", rc == 1 and 'typed figure "25"' in out and '"fraud"' in out, out)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
