"""Verify outputs/history.json against the committee PDFs it cites.

Usage:
    .venv/bin/python scripts/verify_history.py [HISTORY_JSON] [--pdf-dir DIR]

Checks (exit code 1 if any fails):
  1. schema: required top-level keys and list types; every record in the
     record lists has an id (unique) and a source; scoring_method.status is
     'found' or 'not_found'; gaps are {item, reason}.
  2. sources: every source reference anywhere in the file (any object holding
     file + pdf_page + quote) names a PDF in the directory and a page inside it.
  3. quotes: every excerpt of every quote (excerpts joined by ' … ') appears on
     its stated page in the pdftotext plain OR -layout text, after collapsing
     whitespace runs to one space. Nothing else is normalised.
     Excerpts must be >= 4 characters; a whole quote >= 12.
  4. values: the record's own text fields (title, opinion, band, label, ...)
     must appear in its quote, so a correct quote cannot carry a wrong value:
     as one string, or (for tables whose layout text interleaves columns) as
     the value's words in the same order.

Requires pdftotext (Homebrew poppler).
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SEP = " … "
MIN_EXCERPT, MIN_QUOTE = 4, 12
TOP = {"generated_at": str, "sources": list, "audit_coverage": dict, "agreed_actions": list,
       "risk_themes": list, "scoring_method": dict, "discrepancies": list, "gaps": list}
COVERAGE_LISTS = ("completed_audits", "follow_ups", "advisory_reviews")
# String fields whose value must appear verbatim (whitespace-collapsed) in the record's quote.
VALUE_FIELDS = ("title", "opinion", "report_opinion", "implementation_progress", "label",
                "impact_label", "band", "score_range", "appetite", "theme", "level")


def norm(s):
    return " ".join((s or "").split())


def pdftotext(pdf, layout):
    cmd = ["pdftotext", "-enc", "UTF-8"] + (["-layout"] if layout else []) + [str(pdf), "-"]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        sys.exit(f"STOP: pdftotext failed on {pdf}: {out.stderr.strip()}")
    pages = out.stdout.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return pages


class Pdfs:
    def __init__(self, pdf_dir):
        self.dir, self.cache = pdf_dir, {}

    def pages(self, file):
        name = Path(file).name
        if name not in self.cache:
            path = self.dir / name
            if not path.is_file():
                self.cache[name] = None
            else:
                pl, ly = pdftotext(path, False), pdftotext(path, True)
                self.cache[name] = {i: (norm(a), norm(b)) for i, (a, b) in enumerate(zip(pl, ly), 1)}
        return self.cache[name]


def source_refs(obj, path="$"):
    """Yield (json_path, ref) for every source reference in the tree."""
    if isinstance(obj, dict):
        if {"file", "pdf_page", "quote"} <= obj.keys():
            yield path, obj
        for k, v in obj.items():
            yield from source_refs(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from source_refs(v, f"{path}[{i}]")


def record_sources(rec):
    if isinstance(rec.get("source"), dict):
        return [rec["source"]]
    if isinstance(rec.get("sources"), list):
        return [s for s in rec["sources"] if isinstance(s, dict)]
    return []


def check_ref(path, ref, pdfs, errors):
    file, page, quote = ref.get("file"), ref.get("pdf_page"), ref.get("quote")
    if not isinstance(file, str) or not isinstance(quote, str) \
            or not isinstance(page, int) or isinstance(page, bool):
        errors.append(f"{path}: file and quote must be strings, pdf_page an integer")
        return
    pages = pdfs.pages(file)
    if pages is None:
        errors.append(f"{path}: file '{file}' not found in {pdfs.dir}")
        return
    if page not in pages:
        errors.append(f"{path}: pdf_page {page} not in '{Path(file).name}' (1-{len(pages)})")
        return
    if len(norm(quote).replace(SEP.strip(), "")) < MIN_QUOTE:
        errors.append(f"{path}: quote shorter than {MIN_QUOTE} characters: \"{norm(quote)}\"")
    for ex in quote.split(SEP):
        ex = norm(ex)
        if len(ex) < MIN_EXCERPT:
            errors.append(f"{path}: excerpt shorter than {MIN_EXCERPT} characters: \"{ex}\"")
        elif not any(ex in h for h in pages[page]):
            errors.append(f"{path}: excerpt not found on page {page} of {Path(file).name}: \"{ex[:90]}\"")


def in_order(value, text):
    """Every word of value appears in text, in order (layout tables interleave
    columns, so a cell like 'Limited Assurance' can be split by another cell)."""
    words, pos = text.split(), 0
    for w in value.split():
        try:
            pos = words.index(w, pos) + 1
        except ValueError:
            return False
    return True


def check_values(path, rec, errors):
    srcs = record_sources(rec)
    if not srcs:
        return
    text = " ".join(norm(s.get("quote", "")).replace(SEP.strip(), " ") for s in srcs)
    for f in VALUE_FIELDS:
        v = rec.get(f)
        if isinstance(v, str) and v.strip() and not (norm(v) in text or in_order(norm(v), text)):
            errors.append(f"{path}: {f} \"{norm(v)[:60]}\" does not appear in its quote")


def check_record(path, rec, errors, ids, need_id=True):
    if not isinstance(rec, dict):
        errors.append(f"{path}: not an object")
        return
    if need_id:
        rid = rec.get("id")
        if not isinstance(rid, str) or not rid:
            errors.append(f"{path}: missing 'id'")
        elif rid in ids:
            errors.append(f"{path}: duplicate id '{rid}'")
        else:
            ids.add(rid)
    if not record_sources(rec):
        errors.append(f"{path}: no 'source' (or 'sources' list); every item must cite the papers")
    check_values(path, rec, errors)


def main():
    args = sys.argv[1:]
    pdf_dir = Path("data/committee")
    if "--pdf-dir" in args:
        i = args.index("--pdf-dir")
        pdf_dir = Path(args[i + 1])
        del args[i:i + 2]
    hist_path = Path(args[0] if args else "outputs/history.json")

    if not shutil.which("pdftotext"):
        sys.exit("STOP: pdftotext not found (brew install poppler)")
    if not hist_path.is_file():
        sys.exit(f"STOP: {hist_path} not found")
    if not pdf_dir.is_dir() or not list(pdf_dir.glob("*.pdf")):
        sys.exit(f"STOP: no PDFs in {pdf_dir}")
    try:
        data = json.loads(hist_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"STOP: {hist_path} is not valid JSON: {e}")

    errors, ids, pdfs = [], set(), Pdfs(pdf_dir)

    # 1. schema
    for k, t in TOP.items():
        if not isinstance(data.get(k), t):
            errors.append(f"top level: '{k}' missing or not a {t.__name__}")
    for k in data:
        if k not in TOP:
            errors.append(f"top level: unexpected key '{k}'")
    cov = data.get("audit_coverage") if isinstance(data.get("audit_coverage"), dict) else {}
    for k in COVERAGE_LISTS:
        if not isinstance(cov.get(k), list):
            errors.append(f"audit_coverage: '{k}' missing or not a list")
    for k in cov:
        if k not in COVERAGE_LISTS:
            errors.append(f"audit_coverage: unexpected key '{k}'")
    for k in COVERAGE_LISTS:
        for i, rec in enumerate(cov.get(k) or []):
            check_record(f"audit_coverage.{k}[{i}]", rec, errors, ids)
    for k in ("agreed_actions", "risk_themes", "discrepancies"):
        for i, rec in enumerate(data.get(k) or []):
            check_record(f"{k}[{i}]", rec, errors, ids)
    for i, d in enumerate(data.get("discrepancies") or []):
        if isinstance(d, dict) and not (isinstance(d.get("description"), str) and d["description"].strip()):
            errors.append(f"discrepancies[{i}]: needs a 'description'")

    sm = data.get("scoring_method") if isinstance(data.get("scoring_method"), dict) else {}
    status = sm.get("status")
    if status not in ("found", "not_found"):
        errors.append("scoring_method.status must be 'found' or 'not_found'")
    elif status == "not_found":
        if not any(isinstance(g, dict) and "scor" in str(g.get("item", "")).lower()
                   for g in data.get("gaps") or []):
            errors.append("scoring_method is 'not_found' but no gap explains it")
    else:
        for k in ("likelihood_scale", "impact_scale", "bands"):
            if not isinstance(sm.get(k), list) or not sm[k]:
                errors.append(f"scoring_method.{k}: missing or empty while status is 'found'")
        for k, v in sm.items():
            if isinstance(v, list):
                for i, rec in enumerate(v):
                    check_record(f"scoring_method.{k}[{i}]", rec, errors, ids, need_id=False)
            elif isinstance(v, dict):
                for kk, vv in v.items():
                    if isinstance(vv, list):
                        for i, rec in enumerate(vv):
                            check_record(f"scoring_method.{k}.{kk}[{i}]", rec, errors, ids, need_id=False)
        rows = (sm.get("matrix") or {}).get("rows") if isinstance(sm.get("matrix"), dict) else None
        if isinstance(rows, list):
            for i, row in enumerate(rows):
                for j, cell in enumerate(row.get("cells") or []) if isinstance(row, dict) else []:
                    if isinstance(cell, dict):
                        check_values(f"scoring_method.matrix.rows[{i}].cells[{j}]",
                                     {**cell, "source": row.get("source")}, errors)

    for i, g in enumerate(data.get("gaps") or []):
        if not isinstance(g, dict) or not all(isinstance(g.get(k), str) and g[k].strip()
                                              for k in ("item", "reason")):
            errors.append(f"gaps[{i}]: needs 'item' and 'reason' strings")

    # 2-3. every source reference anywhere
    refs = list(source_refs(data))
    if not refs:
        errors.append("no source references found")
    for path, ref in refs:
        check_ref(path, ref, pdfs, errors)

    n_items = sum(len(cov.get(k) or []) for k in COVERAGE_LISTS)
    print(f"{n_items} audit-coverage items, {len(data.get('agreed_actions') or [])} agreed actions, "
          f"{len(data.get('risk_themes') or [])} risk themes, scoring method: {status}, "
          f"{len(data.get('discrepancies') or [])} discrepancies, {len(data.get('gaps') or [])} gaps; "
          f"{len(refs)} source references checked")
    if errors:
        print(f"{len(errors)} FAILURE(S):")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
