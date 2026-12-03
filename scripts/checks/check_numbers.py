"""Number check.

Every figure in planning-memo.md, risk-control-matrix.md and audit-program.md
that has three or more digits or a £ sign must be a value in analytics.json,
pack-figures.json, rules.json or outputs/samples/*.csv, as displayed (same
decimals; a % figure is matched against value × 100).

Skipped, because they are not figures: inline `code` (ids, paths, file names),
row ids (stem!row), rule/risk/control/test/PBC/history ids, dates and
timestamps, four-digit years (1900–2099 without £, comma or decimals), clause
and page references (after "clause", "para", "page", "section", "App X", a
"(6.16)" after a rule id, and table columns headed Clause or Page), and
alphanumeric tokens such as hashes or "v2".

Also checks the documents and sample files are the ones pack-figures.json was
written with (sha256 under `files`), so figures are never checked against a
stale pack-figures.json.
"""
import csv
import hashlib
import json
import re

from common import ROW_ID, Check, md_tables, parse_args

DOCS = ("planning-memo.md", "risk-control-matrix.md", "audit-program.md")
CODE = re.compile(r"`[^`]*`")
IDS = re.compile(r"\b(?:CPR|PBC|AUD|FU|ADV|RT|DISC|[RCT])-\d+(?:-\d+)?\b")
DATES = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?)?\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
CLAUSE = re.compile(r"\b(?:clauses?|para(?:graph)?s?|pages?|p\.|section|App(?:endix)?\s+[A-Z](?:\s+row)?)\s*[\d.]+(?:\s*(?:,|and|to|–|-)\s*[\d.]+)*", re.I)
PAREN_CLAUSE = re.compile(r"\(\s*\d+(?:\.\d+)+[^)]*\)")
FIG = re.compile(r"(?<![\w.,£])(£\s?)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s?%)?(?![\w])")
SKIP_COLS = {"clause", "page"}


def leaves(x):
    if isinstance(x, bool):
        return
    if isinstance(x, (int, float)):
        yield float(x)
    elif isinstance(x, str):
        try:
            yield float(x.replace(",", ""))
        except ValueError:
            return
    elif isinstance(x, dict):
        for v in x.values():
            yield from leaves(v)
    elif isinstance(x, list):
        for v in x:
            yield from leaves(v)


def keys(values):
    """Displayed forms of every source value: plain and ×100, at 0–2 decimals."""
    plain, pct = set(), set()
    for v in values:
        for d in (0, 1, 2):
            plain.add(f"{v:.{d}f}")
            pct.add(f"{v * 100:.{d}f}")
    return plain, pct


def scrub(line):
    for rx in (CODE, ROW_ID, IDS, DATES, CLAUSE, PAREN_CLAUSE):
        line = rx.sub(" ", line)
    return line


def main():
    out, _ = parse_args(__doc__)
    c = Check("numbers")
    pf = c.json(out / "pack-figures.json")
    sources = {"analytics.json": c.json(out / "analytics.json"), "pack-figures.json": pf,
               "rules.json": c.json(out / "rules.json")}
    values = [v for doc in sources.values() for v in leaves(doc)]
    sdir = out / "samples"
    n_csv = 0
    for f in sorted(sdir.glob("*.csv")) if sdir.is_dir() else []:
        n_csv += 1
        with f.open(newline="", encoding="utf-8") as fh:
            for row in csv.reader(fh):
                for cell in row:
                    try:
                        values.append(float(cell.replace(",", "")))
                    except ValueError:
                        pass
    plain, pct = keys(values)

    # the pack on disk is the pack pack-figures.json describes
    files = pf.get("files")
    if not isinstance(files, dict) or not files:
        c.fail("pack-figures.json has no 'files' fingerprints: rebuild the pack with build_pack.py")
    else:
        for rel, h in files.items():
            p = out / rel
            if not p.is_file():
                c.fail(f"{rel}: listed in pack-figures.json but missing")
            elif hashlib.sha256(p.read_bytes()).hexdigest() != h:
                c.fail(f"{rel}: differs from the version pack-figures.json (v{pf.get('pack_version')}) was written with")

    checked = 0
    for name in DOCS:
        text = c.text(out / name)
        skip_cells = {}
        for header, cells, ln in md_tables(text):
            for i, h in enumerate(header):
                if h.lower() in SKIP_COLS and i < len(cells):
                    skip_cells.setdefault(ln, []).append(cells[i])
        for ln, line in enumerate(text.splitlines(), start=1):
            for cell in skip_cells.get(ln, []):
                line = line.replace(f"| {cell} |", "|  |", 1)
            for m in FIG.finditer(scrub(line)):
                pound, whole, dec, per = m.group(1), m.group(2), m.group(3) or "", m.group(4)
                digits = re.sub(r"\D", "", whole + dec)
                if not pound and len(digits) < 3:
                    continue
                if not pound and not per and not dec and "," not in whole and re.fullmatch(r"(19|20)\d\d", whole):
                    continue  # a year
                checked += 1
                tok = f"{float(whole.replace(',', '') + dec):.{len(dec) - 1 if dec else 0}f}"
                if tok not in (pct if per else plain):
                    c.fail(f"{name}:{ln}: {m.group(0).strip()} is not a value in analytics.json, "
                           "pack-figures.json, rules.json or samples/*.csv")
    c.finish(f"pack v{pf.get('pack_version', '?')}; {checked} figure(s) checked in {len(DOCS)} documents "
             f"against {len(values)} source values ({n_csv} sample file(s))")


if __name__ == "__main__":
    main()
