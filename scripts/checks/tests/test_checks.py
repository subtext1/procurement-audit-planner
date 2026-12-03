"""Test the QA checks on real data, with planted faults.

Usage: .venv/bin/python scripts/checks/tests/test_checks.py

Copies outputs/ to a temp folder, writes a SCAFFOLD audit-plan.json there (one
control and one test per approved risk, generated mechanically; not a real
plan), builds the pack with build_pack.py against the real register, analytics
and spend data, writes a closed challenges.md, and checks that all four checks
pass. Then plants one fault per copy and checks the right check catches it:
a bad figure, a missing row, a workbook mismatch, a bad rule quote excerpt,
an open challenge, an unaccounted rule and a rejected High risk with no
reason. Never writes to outputs/ or data/.
"""
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHECKS = ROOT / "scripts" / "checks"
PACK = ROOT / ".claude" / "skills" / "audit-program" / "build_pack.py"
REGISTER = ROOT / ".claude" / "skills" / "risk-assessment" / "build_register.py"
DATA = ROOT / "data"
PY = sys.executable

SOURCES = {  # risk -> sample recipe on a real analytics-full list
    "R-01": {"source": "split_purchases.csv", "filter": [{"column": "tag", "op": "ne", "value": "placement"}],
             "sort": [{"column": "total", "order": "desc"}], "method": "top"},
    "R-02": {"source": "off_contract.csv", "filter": [{"column": "primary_tag", "op": "ne", "value": "placement"}],
             "sort": [{"column": "gbp_window", "order": "desc"}], "method": "top", "rows_per_item": 2},
    "R-03": {"source": "spend_vs_award.csv", "filter": [{"column": "flag", "op": "eq", "value": True}],
             "sort": [{"column": "ratio", "order": "desc"}], "method": "top", "rows_per_item": 2},
    "R-04": {"source": "duplicates.csv", "filter": [{"column": "tag", "op": "ne", "value": "placement"}],
             "sort": [{"column": "extra_gbp", "order": "desc"}], "method": "systematic"},
    "R-08": {"source": "spend_clean.csv", "filter": [{"column": "tag", "op": "eq", "value": "placement"}],
             "sort": [{"column": "net_amount", "order": "desc"}], "method": "systematic"},
}
DEFAULT = {"source": "threshold_clustering.csv", "filter": [{"column": "tag", "op": "ne", "value": "placement"}],
           "sort": [{"column": "amount", "order": "desc"}], "method": "top"}


def run(args):
    p = subprocess.run([PY, *map(str, args)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def check(name, d):
    return run([CHECKS / f"check_{name}.py", "--outputs", d, "--data", DATA])


def scaffold(d):
    ratings = {r["risk_id"]: r for r in json.loads((d / "risk-ratings.json").read_text())["risks"]}
    rules = [r["rule_id"] for r in json.loads((d / "rules.json").read_text())["rules"]]
    rc, out = run([PACK, "--dir", d, "--gate"])
    assert rc == 0, out
    version = re.search(r"GATE OPEN: (Revision \d+)", out).group(1)
    approved = re.search(r"approved: ([R\-\d, ]+);", out).group(1).split(", ")
    risks, cited = [], set()
    for rid in approved:
        n, rule = rid.split("-")[1], ratings[rid]["rule_ids"][0]
        cited |= set(ratings[rid]["rule_ids"])
        risks.append({"risk_id": rid,
                      "controls": [{"control_id": f"C-{n}-1", "description": f"Scaffold control [rule:{rule}]"}],
                      "tests": [{"test_id": f"T-{n}-1", "control_ids": [f"C-{n}-1"],
                                 "step": f"Scaffold test step [rule:{rule}]",
                                 "sample": {"kind": "data", **SOURCES.get(rid, DEFAULT), "rationale": "scaffold recipe"},
                                 "pbc": ["Scaffold document request"]}]})
    plan = {"generated_at": "scaffold", "register_version": version,
            "memo": {"objective": "Scaffold objective.", "background": "Scaffold background.",
                     "approach": "Scaffold approach.",
                     "limitations": "Off-contract total {{$.tests.off_contract.gbp_total}}; duplicate share "
                                    "{{$.tests.threshold_clustering.counts.per_tier.T25000.share_of_half_to_tier_range}}."},
            "risks": risks,
            "rules_not_tested": [{"rule_id": x, "reason": "Scaffold: not in an approved risk."} for x in rules if x not in cited]}
    (d / "audit-plan.json").write_text(json.dumps(plan, indent=1))
    rc, out = run([PACK, "--dir", d])
    assert rc == 0, out
    (d / "challenges.md").write_text(
        "# Challenges\n\n| # | Round | Type | Risk | Challenge (with citation) | Ask | Planner response | Status | Verified |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| 1 | 1 | sample | R-01 | Recipe check [metric:$.tests.split_purchases.counts.clusters] | ask | accepted | resolved | v1 |\n"
        "| 2 | 1 | rating | R-06 | Likelihood vs signal [rule:CPR-75] | for the auditor | for the auditor | for the auditor | — |\n")
    return out.strip().splitlines()[-2]


def copy(base, root, name, edit=None):
    d = root / name
    shutil.copytree(base, d)
    if edit:
        edit(d)
    return d


def first_sample(d):
    return sorted((d / "samples").glob("T-*.csv"))[0]


def rewrite_csv(p, fn):
    rows = list(csv.DictReader(p.open(newline="", encoding="utf-8")))
    fn(rows)
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return rows


results = []


def expect(name, ok, out):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        print("      " + out.strip().replace("\n", "\n      "))


def main():
    root = Path(tempfile.mkdtemp(prefix="qa_checks_"))
    try:
        base = root / "base"
        shutil.copytree(ROOT / "outputs", base)
        built = scaffold(base)
        print(f"scaffold pack on real data: {built}\n")

        for name in ("quotes", "numbers", "trace", "samples"):
            rc, out = check(name, base)
            expect(f"{name}: passes on the real-data pack", rc == 0, out)
            print("      " + out.strip().splitlines()[-1])
        rc, out = run([CHECKS / "run_checks.py", "--outputs", base, "--data", DATA])
        expect("run_checks: table and READY FOR SIGN-OFF", rc == 0 and "| samples | PASS |" in out
               and "VERDICT: READY FOR SIGN-OFF" in out, out)

        # planted bad figure: a £ figure that is in no source
        def bad_figure(d):
            p = d / "planning-memo.md"
            t = p.read_text()
            t2 = re.sub(r"\*\*£[\d,]+\*\*", "**£12,345,679**", t, count=1)
            assert t2 != t
            p.write_text(t2)
        d = copy(base, root, "bad_figure", bad_figure)
        rc, out = check("numbers", d)
        expect("numbers: catches a planted bad figure", rc == 1 and "£12,345,679 is not a value" in out, out)

        # planted bad figure that keeps the file fingerprint consistent is still caught
        def bad_figure_refingerprinted(d):
            bad_figure(d)
            import hashlib
            pf = json.loads((d / "pack-figures.json").read_text())
            pf["files"]["planning-memo.md"] = hashlib.sha256((d / "planning-memo.md").read_bytes()).hexdigest()
            (d / "pack-figures.json").write_text(json.dumps(pf))
        d = copy(base, root, "bad_figure_fp", bad_figure_refingerprinted)
        rc, out = check("numbers", d)
        expect("numbers: catches it on value alone (fingerprint matches)",
               rc == 1 and "£12,345,679 is not a value" in out and "differs from the version" not in out, out)

        # planted missing row: a sampled row id that is not in spend_clean.csv
        def missing_row(d):
            rewrite_csv(first_sample(d), lambda rows: rows[0].update(row_id=rows[0]["row_id"].rsplit("!", 1)[0] + "!999999"))
        d = copy(base, root, "missing_row", missing_row)
        rc, out = check("samples", d)
        expect("samples: catches a planted missing row", rc == 1 and "!999999 not in spend_clean.csv" in out, out)

        # planted workbook mismatch: spend_clean and the sample agree, but point to the wrong sheet row
        def wrong_sheet_row(d):
            p = first_sample(d)
            rid = list(csv.DictReader(p.open()))[0]["row_id"]
            sc = d / "analytics-full" / "spend_clean.csv"
            rows = rewrite_csv(sc, lambda rows: [r.update(sheet_row=str(int(r["sheet_row"]) + 1)) for r in rows if r["row_id"] == rid])
            rewrite_csv(p, lambda rows: [r.update(sheet_row=str(int(r["sheet_row"]) + 1)) for r in rows if r["row_id"] == rid])
            return rows
        d = copy(base, root, "wrong_sheet_row", wrong_sheet_row)
        rc, out = check("samples", d)
        expect("samples: catches a row that differs in the council's workbook",
               rc == 1 and re.search(r"(supplier|net amount) at .+ row \d+ differs", out) is not None, out)

        # rule quote excerpts in the register: one right, one wrong
        rules = {r["rule_id"]: r for r in json.loads((base / "rules.json").read_text())["rules"]}
        good = rules["CPR-03"]["verbatim_quote"]
        def excerpts(d, text):
            p = d / "risk-register.md"
            p.write_text(p.read_text() + "\n" + text + "\n")
        d = copy(base, root, "quote_good", lambda d: excerpts(d, f'- CPR-03 (6.1): "{good}"'))
        rc, out = check("quotes", d)
        expect("quotes: a correct register excerpt passes and is counted", rc == 0 and "1 rule quote excerpt" in out, out)
        bad = good.replace("500,000", "600,000")
        d = copy(base, root, "quote_bad", lambda d: excerpts(d, f'- `rule:CPR-03` "{bad}"'))
        rc, out = check("quotes", d)
        expect("quotes: catches an excerpt that differs from rules.json", rc == 1 and "CPR-03 excerpt" in out, out)

        # trace: open challenge, row with no evidence, unaccounted rule, rejected High risk with no reason
        d = copy(base, root, "open_challenge", lambda d: (d / "challenges.md").write_text(
            (d / "challenges.md").read_text() + "| 3 | 2 | test | R-02 | Step too vague | ask | — | open | — |\n"))
        rc, out = check("trace", d)
        expect("trace: catches an open challenge and one citing no evidence",
               rc == 1 and "#3 status 'open'" in out and "#3 cites no evidence" in out, out)

        def drop_rule(d):
            p = json.loads((d / "audit-plan.json").read_text())
            p["rules_not_tested"] = p["rules_not_tested"][1:]
            (d / "audit-plan.json").write_text(json.dumps(p))
        d = copy(base, root, "unaccounted_rule", drop_rule)
        rc, out = check("trace", d)
        expect("trace: catches an unaccounted rule", rc == 1 and "not listed as not tested" in out, out)

        def blank_reason(d):  # the auditor's rejection reason removed and the register rebuilt on it
            p = d / "auditor-comments.md"
            p.write_text(re.sub(r"(\| R-10 \|.*\| reject \|)[^|]*\|", r"\1  |", p.read_text()))
            r = json.loads((d / "risk-ratings.json").read_text())
            r["revision"] = {"number": r["revision"]["number"] + 1, "changes": []}
            (d / "risk-ratings.json").write_text(json.dumps(r))
            rc, out = run([REGISTER, "--dir", d])
            assert rc == 0, out
        d = copy(base, root, "high_no_reason", blank_reason)
        rc, out = check("trace", d)
        expect("trace: catches a rejected High risk with no recorded reason",
               rc == 1 and "R-10: High risk" in out and "without a recorded reason" in out, out)

        d = copy(base, root, "blocked", missing_row)
        rc, out = run([CHECKS / "run_checks.py", "--outputs", d, "--data", DATA])
        expect("run_checks: any failure gives BLOCKED", rc == 1 and "| samples | FAIL |" in out and "VERDICT: BLOCKED" in out, out)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
