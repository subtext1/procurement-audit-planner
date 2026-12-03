"""Quote check.

1. Runs the extract-rules verifier (.claude/skills/extract-rules/verify_quotes.py)
   on rules.json against data/contract-rules.pdf: every verbatim_quote excerpt
   on its stated page, plus schema and clause coverage.
2. Checks every rule quote excerpt in risk-register.md matches rules.json.
   An excerpt is quoted text ("..." or “...”, at least 12 characters) that
   directly follows a rule id, optionally with `rule:`, backticks and a
   (clause) in between, e.g. CPR-14 (6.16): "No contract shall ...". It must
   appear, after collapsing whitespace, inside that rule's verbatim_quote (or
   one of its " … " excerpts). The number of excerpts found is printed, so a pass
   with none is visible as such.
"""
import re
import subprocess
import sys

from common import ROOT, Check, parse_args

VERIFIER = ROOT / ".claude" / "skills" / "extract-rules" / "verify_quotes.py"
EXCERPT = re.compile(r"`?(?:rule:)?(CPR-\d+)`?(?:\s*\([^)]*\))?\s*[:—–-]?\s*[\"“]([^\"”]{12,})[\"”]")


def norm(s):
    return " ".join(s.split())


def main():
    out, data = parse_args(__doc__)
    c = Check("quotes")
    rules_p, pdf = out / "rules.json", data / "contract-rules.pdf"
    rules = c.json(rules_p)
    if not pdf.is_file():
        c.stop(f"{pdf} not found")
    p = subprocess.run([sys.executable, str(VERIFIER), str(rules_p), "--pdf", str(pdf)], capture_output=True, text=True)
    vlines = (p.stdout + p.stderr).strip().splitlines()
    if p.returncode != 0:
        fails = [l.strip()[2:] for l in vlines if l.strip().startswith("- ")] or vlines[-3:]
        for f in fails:
            c.fail(f"verify_quotes: {f}")
    by_id = {r["rule_id"]: r for r in rules.get("rules", [])}
    reg = c.text(out / "risk-register.md")
    n = 0
    for ln, line in enumerate(reg.splitlines(), start=1):
        for m in EXCERPT.finditer(line):
            n += 1
            rid, ex = m.group(1), norm(m.group(2)).strip(" …")
            if rid not in by_id:
                c.fail(f"risk-register.md:{ln}: excerpt attributed to {rid}, which is not in rules.json")
                continue
            q = norm(by_id[rid]["verbatim_quote"])
            parts = [norm(x) for x in by_id[rid]["verbatim_quote"].split("…")]
            if ex not in q and not any(ex in x for x in parts):
                c.fail(f"risk-register.md:{ln}: {rid} excerpt \"{ex[:80]}\" does not match its verbatim_quote in rules.json")
    c.finish(f"verifier: {vlines[-1] if vlines else 'no output'}; {len(by_id)} rules; "
             f"{n} rule quote excerpt(s) in risk-register.md")


if __name__ == "__main__":
    main()
