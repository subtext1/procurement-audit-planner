"""Verify outputs/rules.json against its schema and data/contract-rules.pdf.

Usage:
    .venv/bin/python .claude/skills/extract-rules/verify_quotes.py [RULES_JSON] [--pdf PDF]

Checks, all of which must pass (exit code 1 otherwise):
  1. schema: top-level keys, every rule field and type, enums, threshold logic
  2. rule_id: CPR-01, CPR-02, ... sequential with no gaps
  3. parameters: every *_param a rule uses is declared; every declared
     parameter is used; every value is null (never filled in from memory)
  4. quotes: every excerpt of every verbatim_quote (rules, parameters, notes)
     appears on its stated page, in the pdftotext plain OR -layout text of that
     page, after collapsing whitespace runs to one space. Nothing else is
     normalised: curly quotes, dashes and spelling must match exactly.
  5. coverage: every numbered clause in the PDF and every appendix item is in
     rules or excluded (a clause also counts as covered through a listed
     ancestor or descendant); every clause cited exists in the PDF.

Requires pdftotext (Homebrew poppler).
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SEP = " … "  # joins excerpts: space, horizontal ellipsis, space
MIN_EXCERPT = 12  # characters; stops trivially short "quotes"
TYPES = {"threshold", "approval", "process", "record", "anti-avoidance"}
SCOPES = {"goods_services", "works", "concessions", "light_touch", "all"}
EVIDENCE = {"spend_data", "contracts_finder", "procurement_portal",
            "approval_record", "contract_file", "register", "case_record"}
NULL = type(None)
RULE_FIELDS = {
    "rule_id": str, "clause": str, "page": (int, list), "type": str,
    "scope": list, "condition": str,
    "threshold_low": (int, NULL), "threshold_low_param": (str, NULL),
    "low_inclusive": (bool, NULL),
    "threshold_high": (int, NULL), "threshold_high_param": (str, NULL),
    "high_inclusive": (bool, NULL),
    "required_action": (str, NULL), "approver": (str, NULL),
    "evidence_source": list, "verbatim_quote": str,
}
# "value" accepts any type here; a non-null value is reported by its own check.
PARAM_FIELDS = {"value": object, "unit": str, "defined_in": str,
                "page": (int, list), "description": str, "verbatim_quote": str}
# Appendix items as numbered in SKILL.md, each with label text that must be
# present in the PDF so a changed PDF fails loudly instead of silently passing.
APPENDIX_ITEMS = {
    "App A row 1": "up to relevant Threshold",
    "App A row 2": "Above the relevant",
    "App A row 3": "Above £500,000 and less",
    "App A row 4": "£2.5million or more",
    "App B row A": "Above £1,000 and",
    "App B row B1": "Goods and Services: £25,000 or more",
    "App B row B2": "Light Touch contracts: £25,000 or more",
    "App B row C": "Above £500,000 and less than the Threshold",
    "App B row D": "Above Threshold",
    "App B notes": "Refer to the local supplier policy for the definition.",
    "App C row A": "The proposed contract is excluded under the",
    "App C row B": "Selection Regime (PSR)",
    "App C row C": "Purchasing Scheme (refer to 8 above)",
    "App C row D": "The proposed contract is an extension to an existing",
    "App C row E": "The proposed contract is a variation of the scope of an",
    "App C row F": "The contract is for the following social care services:",
    "App C closing": "In the interests of clarity where an exemption is applied",
}
CLAUSE_RE = re.compile(r"^\s*(\d+\.\d+(?:\.\d+)*)\s")


def norm(s):
    return " ".join((s or "").split())


def pdftotext(pdf, layout):
    cmd = ["pdftotext", "-enc", "UTF-8"] + (["-layout"] if layout else []) + [str(pdf), "-"]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        sys.exit(f"STOP: pdftotext failed: {out.stderr.strip()}")
    pages = out.stdout.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return pages


def check_fields(obj, spec, label, errors):
    for k, t in spec.items():
        if k not in obj:
            errors.append(f"{label}: missing field '{k}'")
        elif not isinstance(obj[k], t) or (isinstance(obj[k], bool) and t in (int, (int, NULL))):
            errors.append(f"{label}: '{k}' has wrong type {type(obj[k]).__name__}")
    for k in obj:
        if k not in spec:
            errors.append(f"{label}: unexpected field '{k}'")


def check_quote(label, quote, page, pages, errors):
    excerpts = quote.split(SEP)
    page_list = page if isinstance(page, list) else [page] * len(excerpts)
    if len(page_list) != len(excerpts):
        errors.append(f"{label}: page list has {len(page_list)} entries but quote has "
                      f"{len(excerpts)} excerpts (one page per excerpt)")
        return
    for ex, p in zip(excerpts, page_list):
        ex = norm(ex)
        if not isinstance(p, int) or isinstance(p, bool) or p not in pages:
            errors.append(f"{label}: page {p!r} not in PDF (1-{len(pages)})")
        elif len(ex) < MIN_EXCERPT:
            errors.append(f"{label}: excerpt too short (<{MIN_EXCERPT} chars): \"{ex}\"")
        elif "" in ex:
            errors.append(f"{label}: excerpt contains the bullet glyph U+F0B7; quote bullet items as separate excerpts")
        elif not any(ex in h for h in pages[p]):
            errors.append(f"{label}: excerpt not found on page {p}: \"{ex[:90]}\"")


def covered(clause, listed):
    if clause in listed:
        return True
    for x in listed:  # ancestor listed, or a descendant listed
        if clause.startswith(x + ".") or x.startswith(clause + "."):
            return True
    return False


def main():
    args = sys.argv[1:]
    pdf = Path("data/contract-rules.pdf")
    if "--pdf" in args:
        i = args.index("--pdf")
        pdf = Path(args[i + 1])
        del args[i:i + 2]
    rules_path = Path(args[0] if args else "outputs/rules.json")

    if not shutil.which("pdftotext"):
        sys.exit("STOP: pdftotext not found (brew install poppler)")
    for f in (pdf, rules_path):
        if not f.is_file():
            sys.exit(f"STOP: {f} not found")
    try:
        data = json.loads(rules_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"STOP: {rules_path} is not valid JSON: {e}")

    plain, layout = pdftotext(pdf, False), pdftotext(pdf, True)
    if len(plain) != len(layout) or not plain:
        sys.exit(f"STOP: page split mismatch (plain {len(plain)}, layout {len(layout)})")
    pages = {i: [norm(a), norm(b)] for i, (a, b) in enumerate(zip(plain, layout), 1)}
    full_text = " ".join(h for hs in pages.values() for h in hs)

    errors, warnings = [], []
    for k, t in (("source", str), ("parameters", dict), ("rules", list),
                 ("excluded", list), ("notes", list)):
        if not isinstance(data.get(k), t):
            errors.append(f"top level: '{k}' missing or not a {t.__name__}")
    for k in data:
        if k not in ("source", "parameters", "rules", "excluded", "notes"):
            errors.append(f"top level: unexpected key '{k}'")
    params = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}
    rules = data.get("rules") if isinstance(data.get("rules"), list) else []
    excluded = data.get("excluded") if isinstance(data.get("excluded"), list) else []
    notes = data.get("notes") if isinstance(data.get("notes"), list) else []
    if not rules:
        errors.append("top level: 'rules' is empty")

    # parameters
    for name, p in params.items():
        label = f"parameter {name}"
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            errors.append(f"{label}: name must be UPPER_SNAKE_CASE")
        if not isinstance(p, dict):
            errors.append(f"{label}: not an object")
            continue
        if p.get("value") is not None:
            errors.append(f"{label}: value must be null (the PDF names it but gives no figure), "
                          f"got {p.get('value')!r}")
        check_fields(p, PARAM_FIELDS, label, errors)
        if isinstance(p.get("verbatim_quote"), str):
            check_quote(label, p["verbatim_quote"], p.get("page"), pages, errors)

    # rules
    used_params = set()
    for n, r in enumerate(rules, 1):
        if not isinstance(r, dict):
            errors.append(f"rule #{n}: not an object")
            continue
        rid = r.get("rule_id") if isinstance(r.get("rule_id"), str) else f"rule #{n}"
        check_fields(r, RULE_FIELDS, rid, errors)
        if r.get("rule_id") != f"CPR-{n:02d}":
            errors.append(f"{rid}: expected rule_id CPR-{n:02d} (sequential, no gaps)")
        if r.get("type") not in TYPES:
            errors.append(f"{rid}: type {r.get('type')!r} not in {sorted(TYPES)}")
        scope = r.get("scope") if isinstance(r.get("scope"), list) else []
        if not scope or any(s not in SCOPES for s in scope) or len(set(scope)) != len(scope):
            errors.append(f"{rid}: scope {r.get('scope')!r} must be a non-empty list from {sorted(SCOPES)}")
        elif "all" in scope and len(scope) > 1:
            errors.append(f"{rid}: scope 'all' must stand alone")
        ev = r.get("evidence_source") if isinstance(r.get("evidence_source"), list) else []
        if not ev or any(e not in EVIDENCE for e in ev):
            errors.append(f"{rid}: evidence_source {r.get('evidence_source')!r} must be a "
                          f"non-empty list from {sorted(EVIDENCE)}")
        for side in ("low", "high"):
            val, prm = r.get(f"threshold_{side}"), r.get(f"threshold_{side}_param")
            inc = r.get(f"{side}_inclusive")
            if val is not None and prm is not None:
                errors.append(f"{rid}: threshold_{side} has both a figure and a parameter")
            if isinstance(val, int) and not isinstance(val, bool) and val < 0:
                errors.append(f"{rid}: threshold_{side} is negative")
            if (val is not None or prm is not None) != (inc is not None):
                errors.append(f"{rid}: {side}_inclusive must be set exactly when threshold_{side} "
                              f"or threshold_{side}_param is set")
            if prm is not None:
                used_params.add(prm)
                if prm not in params:
                    errors.append(f"{rid}: threshold_{side}_param '{prm}' is not declared in parameters")
        lo, hi = r.get("threshold_low"), r.get("threshold_high")
        if isinstance(lo, int) and isinstance(hi, int) and lo >= hi:
            errors.append(f"{rid}: threshold_low {lo} >= threshold_high {hi}")
        bounds = [r.get(k) for k in ("threshold_low", "threshold_low_param",
                                     "threshold_high", "threshold_high_param")]
        if all(b is None for b in bounds) and not r.get("required_action") and not r.get("approver"):
            errors.append(f"{rid}: not testable (no threshold, required_action or approver)")
        if isinstance(r.get("verbatim_quote"), str):
            check_quote(rid, r["verbatim_quote"], r.get("page"), pages, errors)
    for name in params:
        if name not in used_params:
            errors.append(f"parameter {name}: declared but no rule uses it")
    if rules and not any(isinstance(r, dict) and r.get("type") == "anti-avoidance" for r in rules):
        errors.append("no rule has type 'anti-avoidance'")

    # excluded and notes
    listed = {r.get("clause") for r in rules if isinstance(r, dict)}
    for i, e in enumerate(excluded, 1):
        cl = e.get("clause") if isinstance(e, dict) else None
        cls = cl if isinstance(cl, list) else [cl]
        reason = e.get("reason") if isinstance(e, dict) else None
        if not cls or not all(isinstance(c, str) and c for c in cls):
            errors.append(f"excluded #{i}: 'clause' must be a string or list of strings")
            continue
        if not isinstance(reason, str) or not reason.strip() or "\n" in reason:
            errors.append(f"excluded {cls}: needs a one-line 'reason'")
        listed.update(cls)
    for i, nt in enumerate(notes, 1):
        if not isinstance(nt, dict) or not isinstance(nt.get("clauses"), list) or not nt.get("clauses") \
                or not isinstance(nt.get("issue"), str) or not nt["issue"].strip():
            errors.append(f"note #{i}: needs 'clauses' (non-empty list) and 'issue' (string)")
            continue
        if "verbatim_quote" in nt:
            check_quote(f"note #{i}", nt["verbatim_quote"], nt.get("page"), pages, errors)

    # coverage
    pdf_clauses = []
    for page in layout:
        for line in page.splitlines():
            m = CLAUSE_RE.match(line)
            if m and m.group(1) not in pdf_clauses:
                pdf_clauses.append(m.group(1))
    for item, label_text in APPENDIX_ITEMS.items():
        if norm(label_text) not in full_text:
            errors.append(f"coverage: appendix item '{item}' label text not found in the PDF; "
                          f"the PDF has changed, update APPENDIX_ITEMS and SKILL.md")
    known = set(pdf_clauses) | set(APPENDIX_ITEMS)
    for c in listed:
        if c not in known:
            errors.append(f"coverage: clause '{c}' is cited but does not exist in the PDF")
    missing = [c for c in pdf_clauses + list(APPENDIX_ITEMS) if not covered(c, listed)]
    if missing:
        errors.append(f"coverage: {len(missing)} clause(s) in neither rules nor excluded: "
                      + ", ".join(missing))

    print(f"{len(rules)} rules, {len(params)} parameters, {len(excluded)} excluded entries, "
          f"{len(notes)} notes; PDF: {len(pages)} pages, {len(pdf_clauses)} numbered clauses, "
          f"{len(APPENDIX_ITEMS)} appendix items")
    for w in warnings:
        print("WARNING:", w)
    if errors:
        print(f"{len(errors)} FAILURE(S):")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
