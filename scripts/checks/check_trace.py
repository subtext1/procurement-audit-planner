"""Traceability check.

Scope, scores and bands come from build_pack.py's gate (which recomputes them
with build_register.py), so they match the register the auditor decided on.

1. Every rule in rules.json is cited by an approved (in-scope) risk's rule_ids,
   by a control or a test in audit-plan.json, or listed in rules_not_tested
   with a reason. Rules cited only by a rejected risk are not traced to a
   test, so they need a rules_not_tested entry.
2. Every approved risk has ≥1 control, every control has ≥1 test, the risk
   and each control appear in risk-control-matrix.md, and the risk and each
   test appear in audit-program.md. audit-plan.json is on the current register.
3. Every High risk (band Medium - High or Extreme, i.e. the council's Figure 1
   "High" label and above) is approved, or rejected with the auditor's reason
   recorded in auditor-comments.md.
4. challenges.md exists; every row's challenge cites evidence ([rule:],
   [metric:], [history:], a rule/history id, a pack reference such as T-01-1,
   or a $.path); every row has a closed status (resolved, declined, for the
   auditor); none is open.
"""
import re

from common import Check, md_tables, parse_args

RULE = re.compile(r"\[rule:(CPR-\d+)\]")
EVIDENCE = re.compile(r"\[(?:rule|metric|history):[^\]]+\]|`?(?:rule|metric|history):[^`\s]+`?"
                      r"|\b(?:CPR|AUD|FU|ADV|RT|DISC)-\d+\b|\b[TC]-\d{2,}-\d+\b|\bPBC-\d+\b|\$\.[\w\[\]\".,+\-]+")
HIGH = re.compile(r"\b(High|Extreme)\b", re.I)
CLOSED = {"resolved", "declined", "for the auditor"}


def main():
    out, _ = parse_args(__doc__)
    c = Check("trace")
    bp = load_bp()
    try:
        scope, gate_errors = bp.gate(out)
    except bp.PackError as e:
        c.stop(str(e))
    for e in gate_errors:
        c.fail(f"gate: {e}")
    plan = c.json(out / "audit-plan.json")
    rules = list(scope["ctx"].rules)
    approved = {r["risk_id"]: r for r in scope["approved"]}
    rejected = {r["risk_id"]: r for r in scope["rejected"]}
    if plan.get("register_version") != scope["version"]:
        c.fail(f"audit-plan.json is on register {plan.get('register_version')!r}, current is {scope['version']!r}")

    # 1. rules
    cited = {x for r in approved.values() for x in r["rule_ids"]}
    prisks = {r.get("risk_id"): r for r in plan.get("risks") or []}
    for rid, pr in prisks.items():
        if rid not in approved:
            c.fail(f"{rid}: in audit-plan.json but not an approved risk")
            continue
        for x in pr.get("controls") or []:
            cited |= set(RULE.findall(x.get("description") or ""))
        for t in pr.get("tests") or []:
            cited |= set(RULE.findall(t.get("step") or ""))
    not_tested = {e.get("rule_id"): (e.get("reason") or "").strip() for e in plan.get("rules_not_tested") or []}
    for x in rules:
        if x in cited:
            continue
        if x not in not_tested:
            c.fail(f"{x}: not cited by an approved risk, a control or a test, and not listed as not tested")
        elif not not_tested[x]:
            c.fail(f"{x}: listed as not tested without a reason")

    # 2. risk → control → test, in the plan and in the rendered pack
    matrix = c.text(out / "risk-control-matrix.md")
    program = c.text(out / "audit-program.md")
    for rid in approved:
        pr = prisks.get(rid)
        if not pr:
            c.fail(f"{rid}: approved but not in audit-plan.json")
            continue
        ctrls, tests = pr.get("controls") or [], pr.get("tests") or []
        if not ctrls:
            c.fail(f"{rid}: approved but has no control")
        if not re.search(rf"^\| {rid} ", matrix, re.M):
            c.fail(f"{rid}: not in risk-control-matrix.md")
        if not re.search(rf"^## {rid}\. ", program, re.M):
            c.fail(f"{rid}: not in audit-program.md")
        tested = {cid for t in tests for cid in t.get("control_ids") or []}
        for x in ctrls:
            cid = x.get("control_id")
            if cid not in tested:
                c.fail(f"{cid}: no test tests this control")
            if f"**{cid}**" not in matrix:
                c.fail(f"{cid}: not in risk-control-matrix.md")
        for t in tests:
            if not re.search(rf"^### {re.escape(str(t.get('test_id')))} ", program, re.M):
                c.fail(f"{t.get('test_id')}: not in audit-program.md")

    # 3. High risks in scope or exclusion recorded with a reason
    n_high = 0
    for r in scope["approved"] + scope["rejected"]:
        if not HIGH.search(r["band"]):
            continue
        n_high += 1
        if r["risk_id"] in rejected and not r["comment"].strip():
            c.fail(f"{r['risk_id']}: High risk (score {r['score']}, {r['band']}) rejected without a recorded reason "
                   "in auditor-comments.md")

    # 4. challenges.md
    ch = out / "challenges.md"
    n_ch = 0
    if not ch.is_file():
        c.fail("challenges.md not found")
    else:
        for header, cells, ln in md_tables(ch.read_text(encoding="utf-8")):
            hl = [h.lower() for h in header]
            if "status" not in hl or not any(h.startswith("challenge") for h in hl):
                continue
            n_ch += 1
            row = dict(zip(hl, cells))
            num = cells[0]
            text = next(v for k, v in row.items() if k.startswith("challenge"))
            if not EVIDENCE.search(text):
                c.fail(f"challenges.md:{ln}: challenge #{num} cites no evidence")
            st = row.get("status", "").strip().strip("*`").lower()
            if st not in CLOSED:
                c.fail(f"challenges.md:{ln}: challenge #{num} status '{st or 'blank'}' is not closed "
                       f"({', '.join(sorted(CLOSED))})")
    c.finish(f"{len(rules)} rules ({len(cited & set(rules))} cited, {len(not_tested)} not tested); "
             f"{len(approved)} approved and {len(rejected)} rejected risk(s); {n_high} High; "
             f"{n_ch} challenge row(s)")


def load_bp():
    from common import load_build_pack
    return load_build_pack()


if __name__ == "__main__":
    main()
