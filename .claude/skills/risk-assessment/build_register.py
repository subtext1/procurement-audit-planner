"""Build outputs/risk-register.md and outputs/auditor-comments.md from the
risk-assessor's judgments in outputs/risk-ratings.json.

Usage:
    .venv/bin/python .claude/skills/risk-assessment/build_register.py [--dir OUTPUTS_DIR]

OUTPUTS_DIR (default: outputs) holds the inputs risk-ratings.json,
analytics.json, history.json and rules.json, and receives risk-register.md,
auditor-comments.md and .risk-register-state.json.

The agent judges; this script computes. It:
  - resolves every citation [rule:ID] [metric:$.path] [history:ID];
  - fills every {{$.path}} placeholder from analytics.json (no typed figures);
  - checks the likelihood rubric (L1-L4) against the cited metrics, and the
    repeat-finding uplift against an adverse audit opinion;
  - derives the financial impact level from the council's Table 1 £ ranges;
  - computes score, matrix label and band from the council's scoring method in
    history.json, using one of any conflicting thresholds and marking the other;
  - drops a risk whose likelihood or impact justification has no resolvable
    citation;
  - keeps the auditor's decisions in auditor-comments.md across rewrites, and on
    a re-run after the gate checks that every decision was applied and nothing
    else changed.
Exit 1 (nothing written) on any error the agent must fix. Warnings don't block.
"""
import argparse
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

# ---- conventions (stated in the register header) -------------------------
ROUTINE_TAGS = {"placement"}            # recurring care/education placements: flagged by design
POPULATION_TESTS = {"high_value_suppliers"}  # a population list, not an indicator
ADVERSE_OPINIONS = {"Limited Assurance", "Weak", "Unsatisfactory"}  # opinion levels undefined in the papers
IMPACT_BASES = ("financial", "personal", "assets", "reputation", "compliance")
DECISIONS = ("approve", "reject", "change")
FALLBACK_LABELS = {1: "Very low", 2: "Low", 3: "Medium", 4: "High", 5: "Very high"}
CRITERIA = {
    "L1": "the relevant test ran and flagged nothing",
    "L2": "items flagged only in routine contexts or by the population list, or no data test covers the rule",
    "L3": "items flagged outside routine contexts in one test",
    "L4": "items flagged outside routine contexts in two or more tests bearing on the same control",
}
RISK_FIELDS = ("risk_id", "title", "rule_ids", "statement", "likelihood", "impact", "evidence", "proposed_focus")
PROSE = ("statement", "evidence", "proposed_focus")
BANNED = re.compile(r"\b(fraud\w*|irregular\w*|non-?compliant|breach\w*|avoided|deliberate\w*|wrongdoing)\b", re.I)
TYPED = re.compile(r"£\s?\d[\d,]*(?:\.\d+)?\s?(?:[kKmM]\b|million\b)?|\b\d+(?:\.\d+)?\s?%"
                   r"|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d{2,}(?:\.\d+)?\b")
SEG = re.compile(r'\.([A-Za-z_][A-Za-z0-9_\-]*)|\[(\d+)\]|\["([^"]+)"\]')
PH = re.compile(r"\{\{\s*(\$[^{}]*?)\s*\}\}")
TAG = re.compile(r"\[(rule|metric|history):")
NONROUTINE_PATH = re.compile(r"^\$\.tests\.(\w+)\.by_tag\.(\w+)\.count$")


class BuildError(Exception):
    pass


# ---- paths, citations, placeholders ----------------------------------------
def resolve(doc, path):
    if not isinstance(path, str) or not path.startswith("$"):
        raise KeyError(f"path must start with '$': {path!r}")
    cur, pos = doc, 1
    while pos < len(path):
        m = SEG.match(path, pos)
        if not m:
            raise KeyError(f"bad path syntax at '{path[pos:]}'")
        if m.group(2) is not None:
            i = int(m.group(2))
            if not isinstance(cur, list) or i >= len(cur):
                raise KeyError(f"no index [{i}]")
            cur = cur[i]
        else:
            key = m.group(1) or m.group(3)
            if not isinstance(cur, dict) or key not in cur:
                raise KeyError(f"no key '{key}'")
            cur = cur[key]
        pos = m.end()
    return cur


def metric(analytics, path):
    """Resolve an analytics path; tests that didn't run can't be cited."""
    v = resolve(analytics, path)
    m = re.match(r"^\$\.tests\.(\w+)", path)
    if m and analytics.get("tests", {}).get(m.group(1), {}).get("status") != "run":
        raise KeyError(f"test '{m.group(1)}' did not run")
    return v


def find_tags(text):
    """[(kind, value, start, end)] with balanced brackets, so metric paths may hold [0] or ["k"]."""
    out, i = [], 0
    while True:
        m = TAG.search(text, i)
        if not m:
            return out
        depth, j = 1, m.end()
        while j < len(text) and depth:
            depth += {"[": 1, "]": -1}.get(text[j], 0)
            j += 1
        if depth:
            out.append((m.group(1), text[m.end():].strip(), m.start(), len(text)))
            return out
        out.append((m.group(1), text[m.end():j - 1].strip(), m.start(), j))
        i = j


def fmt(path, v):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise KeyError(f"resolves to {type(v).__name__}, not a number or text")
    if isinstance(v, str):
        return v
    keys = [a or b for a, _, b in SEG.findall(path) if a or b]
    k = (keys[-1] if keys else "").lower()
    if "gbp" in k or k in ("total", "amount", "annualised_estimate", "awarded_value", "annual_award"):
        return f"£{v:,.0f}"
    if "share" in k:
        return f"{v:.1%}"
    if "ratio" in k or "factor" in k:
        return f"{v:,.2f}"
    if isinstance(v, int) or float(v).is_integer():
        return f"{int(v):,}"
    return f"{v:,.2f}"


class Ctx:
    def __init__(self, analytics, history, rules):
        self.analytics, self.history = analytics, history
        self.rules = {r["rule_id"]: r for r in rules.get("rules", [])}
        self.hist = {}
        for k, lst in (history.get("audit_coverage") or {}).items():
            for r in lst:
                self.hist[r["id"]] = r
        for k in ("agreed_actions", "risk_themes", "discrepancies"):
            for r in history.get(k) or []:
                self.hist[r["id"]] = r

    def check_citation(self, kind, val):
        if kind == "rule":
            if val not in self.rules:
                raise KeyError("no such rule_id in rules.json")
        elif kind == "history":
            if val not in self.hist:
                raise KeyError("no such id in history.json")
        else:
            metric(self.analytics, val)

    def citations(self, text):
        ok, bad = [], []
        for kind, val, _, _ in find_tags(text or ""):
            try:
                self.check_citation(kind, val)
                ok.append((kind, val))
            except KeyError as e:
                bad.append(f"[{kind}:{val}] ({e})")
        return ok, bad

    def placeholders(self, text):
        figs, bad = [], []
        for p in PH.findall(text or ""):
            try:
                figs.append((p, fmt(p, metric(self.analytics, p))))
            except KeyError as e:
                bad.append(f"{{{{{p}}}}} ({e})")
        return figs, bad

    def render(self, text):
        text = PH.sub(lambda m: f"**{fmt(m.group(1), metric(self.analytics, m.group(1)))}**", text or "")
        tags = find_tags(text)
        for kind, val, s, e in reversed(tags):
            text = text[:s] + f"`{kind}:{val}`" + text[e:]
        return text


def prose_warnings(rid, field, text):
    bare = PH.sub("", text or "")
    for kind, val, s, e in reversed(find_tags(bare)):
        bare = bare[:s] + bare[e:]
    w = []
    for m in TYPED.finditer(bare):
        w.append(f"{rid} {field}: typed figure \"{m.group(0)}\"; use a {{{{$.path}}}} placeholder")
    for m in BANNED.finditer(bare):
        w.append(f"{rid} {field}: \"{m.group(0)}\" is not indicator language")
    return w


# ---- the council's scoring method -------------------------------------------
def parse_range(s):
    s = " ".join(str(s).split())
    m = re.fullmatch(r"(?i)up to (\d+)", s)
    if m:
        return 1, int(m.group(1))
    m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    raise BuildError(f"history.json: band score_range '{s}' not understood")


AMT = re.compile(r"£?\s*(\d+(?:\.\d+)?)\s*([kKmM])\b")
PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def money(n, unit):
    return float(n) * (1_000 if unit.lower() == "k" else 1_000_000)


class Method:
    def __init__(self, history):
        sm = history.get("scoring_method") or {}
        self.conflicts, self.fallback = [], sm.get("status") != "found"
        if self.fallback:
            self.L = dict(FALLBACK_LABELS)
            self.I = {k: {"label": v, "criteria": {}} for k, v in FALLBACK_LABELS.items()}
            self.cells, self.bands, self.fin, self.crr_alt = {}, [], [], None
            return
        self.L = {r["score"]: r["label"] for r in sm["likelihood_scale"]}
        self.I = {r["score"]: r for r in sm["impact_scale"]}
        if sorted(self.L) != [1, 2, 3, 4, 5] or sorted(self.I) != [1, 2, 3, 4, 5]:
            raise BuildError("history.json: likelihood and impact scales must each have scores 1-5")
        self.cells = {(row["impact_score"], c["likelihood_score"]): (c["score"], c["band"])
                      for row in sm["matrix"]["rows"] for c in row["cells"]}
        if len(self.cells) != 25:
            raise BuildError(f"history.json: matrix has {len(self.cells)} cells, expected 25")
        self.bands = []
        for b in sm["bands"]:
            lo, hi = parse_range(b["score_range"])
            self.bands.append({**b, "lo": lo, "hi": hi})
        self._matrix_vs_table4()
        self._crr(sm)
        self._financial()

    def band(self, score):
        hits = [b for b in self.bands if b["lo"] <= score <= b["hi"]]
        return hits[0] if hits else None

    def _matrix_vs_table4(self):
        prod, labels = [], {}
        for (i, l), (s, lab) in sorted(self.cells.items()):
            if s != i * l:
                prod.append(f"impact {i} × likelihood {l}: cell shows {s}")
            b = self.band(s)
            if b is None:
                self.conflicts.append({"topic": f"score {s}", "used": "no Table 4 band",
                                       "marked": f"Figure 1 label '{lab}'"})
            elif lab.lower() != b["band"].lower():
                labels.setdefault((lab, b["band"]), set()).add(s)
        if prod:
            self.conflicts.append({"topic": "matrix cell scores",
                                   "used": "the Figure 1 cell score",
                                   "marked": "likelihood × impact differs: " + "; ".join(prod)})
        for (lab, band), scores in labels.items():
            self.conflicts.append({
                "topic": f"band name for scores {', '.join(map(str, sorted(scores)))}",
                "used": f"Table 4 band '{band}' (with its escalation and response)",
                "marked": f"Figure 1 matrix label '{lab}', shown beside it"})

    def _crr(self, sm):
        self.crr_alt = None
        crr_bands = [b for b in self.bands if "corporate risk register" in str(b.get("escalation", "")).lower()]
        t4 = min((b["lo"] for b in crr_bands), default=None)
        for rc in sm.get("register_criteria") or []:
            m = re.search(r"(?i)score\s+(\d+)\s+or\s+above", str(rc.get("criterion", "")))
            if m and "corporate" in str(rc.get("register", "")).lower():
                f4 = int(m.group(1))
                if t4 is not None and f4 != t4:
                    self.crr_alt = f4
                    self.conflicts.append({
                        "topic": "Corporate Risk Register threshold",
                        "used": f"Table 4: bands escalated to the Corporate Risk Register (score {t4} or above)",
                        "marked": f"Figure 4: 'Score {f4} or above'; risks scoring {f4}–{t4 - 1} are flagged"})

    def _financial(self):
        lv = []
        for s in sorted(self.I):
            text = str((self.I[s].get("criteria") or {}).get("financial", ""))
            amts = [money(n, u) for n, u in AMT.findall(text)]
            pcts = [float(p) for p in PCT.findall(text)]
            lv.append((s, amts, pcts))
        self.fin = []
        n = len(lv)
        for idx, (s, amts, pcts) in enumerate(lv):
            if not amts:
                self.fin = []
                self.conflicts.append({"topic": "financial impact ranges", "used": "none",
                                       "marked": f"impact {s} has no £ figure; financial basis unavailable"})
                return
            lo = 0.0 if idx == 0 else (amts[0] if len(amts) == 1 or idx == n - 1 else min(amts))
            hi = float("inf") if idx == n - 1 else (amts[-1] if len(amts) == 1 or idx == 0 else max(amts))
            self.fin.append((s, lo, hi, pcts))
        shared = [f"£{self.fin[i][1]:,.0f}" for i in range(1, n) if self.fin[i][1] == self.fin[i - 1][2]]
        gaps = [f"impact {self.fin[i][0]}" for i in range(1, n) if self.fin[i][1] != self.fin[i - 1][2]]
        overlaps = []
        for i in range(1, n):
            a, b = self.fin[i - 1][3], self.fin[i][3]
            if len(a) >= 2 and len(b) >= 2 and b[0] < a[-1]:
                overlaps.append(f"impact {self.fin[i-1][0]} {a[0]}–{a[-1]}% vs impact {self.fin[i][0]} {b[0]}–{b[-1]}%")
        marked = []
        if shared:
            marked.append("adjacent £ ranges share end points " + ", ".join(shared))
        if gaps:
            marked.append("£ ranges don't meet at " + ", ".join(gaps))
        if overlaps:
            marked.append("% of budget ranges overlap (" + "; ".join(overlaps) + ")")
        marked.append("% ranges need the annual budget, which the papers don't give")
        self.conflicts.append({
            "topic": "financial impact ranges (Table 1)",
            "used": "the £ ranges, each level's lower bound inclusive (a shared end point goes to the higher level)",
            "marked": "; ".join(marked)})

    def financial_level(self, v):
        for s, lo, hi, _ in self.fin:
            if lo <= v < hi:
                return s
        return None


# ---- auditor-comments.md ------------------------------------------------------
ROW = re.compile(r"^\|\s*(R-\d+)\s*\|")


def parse_comments(path):
    if not path.is_file():
        return {}, ""
    decisions, general, in_general = {}, [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            in_general = line.strip().lower() == "## general comments"
            continue
        if in_general:
            if not line.startswith("<!--"):
                general.append(line)
            continue
        if ROW.match(line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rid, dec, com = cells[0], cells[-2], cells[-1]
            d = dec.split()[0].lower() if dec else ""
            if d and d not in DECISIONS:
                raise BuildError(f"auditor-comments.md: {rid} decision '{dec}' must be one of {', '.join(DECISIONS)}")
            decisions[rid] = {"decision": d, "comment": com}
    return decisions, "\n".join(general).strip()


def cell(s):
    return " ".join(str(s).replace("|", "/").split())


def write_comments(path, version, rows, decisions, general, current_ids):
    out = [f"# Auditor decisions: risk register ({version})", "",
           "Record one decision per risk in the Decision column: `approve` (in scope as rated), "
           "`reject` (out of scope), or `change` (say what to change in Comment). "
           "Then ask for the risk-assessor to be re-run; the next register will be a revision that "
           "applies these decisions and changes nothing else. Decisions are kept when this file is rewritten.", "",
           "| Risk | Title | Likelihood | Impact | Score | Band | Decision | Comment |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        d = decisions.get(r["risk_id"], {})
        out.append(f"| {r['risk_id']} | {cell(r['title'])} | {r['L']} | {r['I']} | {r['score']} | "
                   f"{cell(r['band'])} | {cell(d.get('decision', ''))} | {cell(d.get('comment', ''))} |")
    orphans = {k: v for k, v in decisions.items() if k not in current_ids and (v["decision"] or v["comment"])}
    if orphans:
        out += ["", "## Decisions for risks no longer in the register", "",
                "| Risk | Decision | Comment |", "|---|---|---|"]
        out += [f"| {k} | {cell(v['decision'])} | {cell(v['comment'])} |" for k, v in sorted(orphans.items())]
    out += ["", "## General comments", "",
            "<!-- Free text, e.g. a risk you want added. Kept when this file is rewritten. -->",
            general or ""]
    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")


# ---- per-risk checks ----------------------------------------------------------
def check_risk(r, ctx, method, override_fields):
    """Return (errors, drop_reason, computed). Drop beats errors."""
    rid = r.get("risk_id", "?")
    errors = []
    for f in RISK_FIELDS:
        if f not in r:
            errors.append(f"{rid}: missing field '{f}'")
    if errors:
        return errors, None, None
    lk, im = r["likelihood"], r["impact"]
    if not isinstance(lk, dict) or not isinstance(im, dict):
        return [f"{rid}: likelihood and impact must be objects"], None, None

    # drop rule first: each justification needs a resolvable citation
    l_ok, l_bad = ctx.citations(lk.get("justification", ""))
    i_ok, i_bad = ctx.citations(im.get("justification", ""))
    missing = [n for n, ok in (("likelihood", l_ok), ("impact", i_ok)) if not ok]
    if missing:
        bad = l_bad + i_bad
        return [], (f"no resolvable citation in the {' and '.join(missing)} justification"
                    + (f"; unresolved: {', '.join(bad)}" if bad else "")), None

    # every other citation and placeholder must resolve
    texts = {**{f: r[f] for f in PROSE}, "likelihood.justification": lk.get("justification", ""),
             "impact.justification": im.get("justification", ""),
             "likelihood.uplift.justification": (lk.get("uplift") or {}).get("justification", "")}
    figures = []
    for f, t in texts.items():
        _, bad = ctx.citations(t)
        figs, pbad = ctx.placeholders(t)
        figures += figs
        errors += [f"{rid} {f}: unresolved citation {b}" for b in bad]
        errors += [f"{rid} {f}: unresolved placeholder {b}" for b in pbad]
    if not isinstance(r["rule_ids"], list) or not r["rule_ids"]:
        errors.append(f"{rid}: rule_ids must be a non-empty list")
    else:
        errors += [f"{rid}: rule_id {x} not in rules.json" for x in r["rule_ids"] if x not in ctx.rules]

    # likelihood rubric
    crit, base = lk.get("criterion"), lk.get("base")
    ev = lk.get("evidence")
    if crit not in CRITERIA or base not in (1, 2, 3, 4) or base != int(str(crit)[1:]):
        errors.append(f"{rid}: likelihood criterion must be L1-L4 with base equal to its number (got {crit!r}, {base!r})")
    elif not isinstance(ev, list):
        errors.append(f"{rid}: likelihood.evidence must be a list of analytics paths")
    else:
        vals = []
        for p in ev:
            try:
                v = metric(ctx.analytics, p)
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise KeyError("not a number")
                vals.append((p, v))
            except KeyError as e:
                errors.append(f"{rid}: likelihood.evidence {p} ({e})")
        def indicator(p):
            m = re.match(r"^\$\.tests\.(\w+)", p)
            return not (m and m.group(1) in POPULATION_TESTS)
        def nonroutine(p):
            m = NONROUTINE_PATH.match(p)
            return bool(m) and m.group(1) not in POPULATION_TESTS and m.group(2) not in ROUTINE_TAGS
        pos = [(p, v) for p, v in vals if v > 0 and indicator(p)]
        nr_tests = {NONROUTINE_PATH.match(p).group(1) for p, v in pos if nonroutine(p)}
        rubric_ok = {
            "L1": bool(vals) and all(v == 0 for _, v in vals if indicator(_)) and any(indicator(p) for p, _ in vals),
            "L2": not vals or bool(pos) or all(not indicator(p) for p, _ in vals),
            "L3": len(nr_tests) >= 1,
            "L4": len(nr_tests) >= 2,
        }.get(crit, False)
        if not rubric_ok and "likelihood" not in override_fields and not any(e.startswith(f"{rid}: likelihood.evidence") for e in errors):
            errors.append(f"{rid}: likelihood {crit} not supported by its evidence ({CRITERIA[crit]}); "
                          f"non-routine indicator tests with items: {sorted(nr_tests) or 'none'}")
    # repeat-finding uplift
    up = lk.get("uplift") or {"applied": False}
    uplift = 0
    if up.get("applied"):
        hid = up.get("history_id")
        rec = ctx.hist.get(hid)
        ops = {rec.get(k) for k in ("opinion", "report_opinion", "implementation_progress")} if rec else set()
        if rec is None:
            errors.append(f"{rid}: uplift history_id {hid!r} not in history.json")
        elif not (ops & ADVERSE_OPINIONS):
            errors.append(f"{rid}: uplift cites {hid}, whose opinion {sorted(o for o in ops if o)} is not adverse "
                          f"({', '.join(sorted(ADVERSE_OPINIONS))})")
        elif ("history", hid) not in ctx.citations(up.get("justification", ""))[0]:
            errors.append(f"{rid}: uplift justification must cite [history:{hid}]")
        uplift = 1
    L = min(5, (base if isinstance(base, int) else 0) + uplift)

    # impact
    I, basis = im.get("score"), im.get("basis")
    if I not in (1, 2, 3, 4, 5):
        errors.append(f"{rid}: impact.score must be 1-5")
    if basis not in IMPACT_BASES:
        errors.append(f"{rid}: impact.basis must be one of {', '.join(IMPACT_BASES)}")
    fin_val = None
    if basis == "financial":
        p = im.get("financial_metric")
        try:
            fin_val = metric(ctx.analytics, p)
            if isinstance(fin_val, bool) or not isinstance(fin_val, (int, float)):
                raise KeyError("not a number")
            lvl = method.financial_level(fin_val) if method.fin else None
            if lvl is None:
                errors.append(f"{rid}: no Table 1 £ range for the financial basis")
            elif lvl != I and "impact" not in override_fields:
                errors.append(f"{rid}: impact.score {I} but Table 1 £ ranges give {lvl} for {fmt(p, fin_val)}")
        except KeyError as e:
            errors.append(f"{rid}: impact.financial_metric {p!r} ({e})")
    if errors:
        return errors, None, None

    s_cell, matrix_label = method.cells.get((I, L), (I * L, None))
    b = method.band(s_cell) if method.bands else None
    return [], None, {"L": L, "base": base, "uplift": uplift, "I": I, "score": s_cell,
                      "band": b, "matrix_label": matrix_label, "figures": figures, "fin_val": fin_val}


# ---- revision logic ------------------------------------------------------------
def diff_fields(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def check_revision(state, ratings, decisions, general):
    """Return (mode, version, revision_number, changes_by_id, errors)."""
    rev = ratings.get("revision")
    risks = {r.get("risk_id"): r for r in ratings.get("risks", [])}
    if state is None:
        if rev:
            return None, None, 0, {}, ["revision block present but there is no previous register to revise"]
        return "draft", "Draft", 0, {}, []
    applied = state.get("decisions_applied", {})
    gate = bool(applied) or any(d["decision"] for d in decisions.values())
    if not gate:
        if rev:
            return None, None, 0, {}, ["revision block present but the auditor has recorded no decisions"]
        return "draft", "Draft", 0, {}, []
    new = {k: v for k, v in decisions.items() if v["decision"] and applied.get(k) != v}
    general_new = bool(general) and general != state.get("general_comments", "")
    prev_n = state.get("revision_number", 0)
    prev = state.get("risks", {})
    diffs = {rid: diff_fields(prev.get(rid, {}), risks.get(rid, {})) for rid in set(prev) | set(risks)}
    diffs = {k: v for k, v in diffs.items() if v}
    errors = []
    if not new and not general_new:
        if diffs:
            errors.append("ratings changed but the auditor has recorded no new decisions: "
                          + "; ".join(f"{k} ({', '.join(v)})" for k, v in sorted(diffs.items())))
        if rev and rev.get("number") != prev_n:
            errors.append(f"revision.number {rev.get('number')} but no new auditor decisions (current revision {prev_n})")
        return "same", state.get("version", "Draft"), prev_n, {c["risk_id"]: c for c in (rev or {}).get("changes", [])}, errors
    if not rev:
        return None, None, 0, {}, ["auditor decisions found in auditor-comments.md: add a 'revision' block "
                                   f"(number {prev_n + 1}) listing the changes made"]
    if rev.get("number") != prev_n + 1:
        errors.append(f"revision.number must be {prev_n + 1}")
    changes = {}
    for c in rev.get("changes") or []:
        rid = c.get("risk_id")
        if rid in changes:
            errors.append(f"revision: {rid} listed twice")
        changes[rid] = c
        fields = c.get("fields")
        if not isinstance(fields, list) or not fields:
            errors.append(f"revision: {rid} needs a non-empty 'fields' list")
            continue
        asked = (new.get(rid, {}).get("decision") == "change") or (c.get("requested_by") == "general" and general_new)
        if not asked:
            errors.append(f"revision: {rid} changed but the auditor did not ask for it "
                          f"(decision: {decisions.get(rid, {}).get('decision') or 'none'})")
        if sorted(fields) != diffs.get(rid, []):
            errors.append(f"revision: {rid} declares fields {sorted(fields)} but the actual changes are {diffs.get(rid, [])}")
    for rid, d in sorted(new.items()):
        if d["decision"] == "change" and rid not in changes:
            errors.append(f"{rid}: auditor decision 'change' ({d['comment'] or 'no comment'}) was not applied")
    for rid, f in sorted(diffs.items()):
        if rid not in risks:
            errors.append(f"{rid}: removed from risk-ratings.json; rejected risks stay and are marked, never deleted")
        elif rid not in changes:
            errors.append(f"{rid}: changed ({', '.join(f)}) but not listed in revision.changes")
    return "revision", f"Revision {prev_n + 1}", prev_n + 1, changes, errors


# ---- render ----------------------------------------------------------------------
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="outputs")
    d = Path(ap.parse_args().dir)
    paths = {k: d / f for k, f in (("ratings", "risk-ratings.json"), ("analytics", "analytics.json"),
                                   ("history", "history.json"), ("rules", "rules.json"))}
    docs = {}
    for k, p in paths.items():
        if not p.is_file():
            sys.exit(f"STOP: {p} not found")
        try:
            docs[k] = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            sys.exit(f"STOP: {p} is not valid JSON: {e}")
    state_p, comments_p, register_p = d / ".risk-register-state.json", d / "auditor-comments.md", d / "risk-register.md"
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else None

    try:
        ctx = Ctx(docs["analytics"], docs["history"], docs["rules"])
        method = Method(docs["history"])
        decisions, general = parse_comments(comments_p)
        ratings = docs["ratings"]
        risks = ratings.get("risks")
        if not isinstance(risks, list) or not risks:
            raise BuildError("risk-ratings.json: 'risks' missing or empty")
        ids = [r.get("risk_id") for r in risks]
        bad_ids = [i for i in ids if not (isinstance(i, str) and re.fullmatch(r"R-\d{2,}", i))]
        if bad_ids or len(set(ids)) != len(ids):
            raise BuildError(f"risk_id must be unique 'R-NN' (bad or duplicate: {bad_ids or ids})")
        mode, version, rev_n, changes, errors = check_revision(state, ratings, decisions, general)
    except BuildError as e:
        sys.exit(f"STOP: {e}")
    except (KeyError, TypeError) as e:
        sys.exit(f"STOP: malformed input: {e}")

    # Auditor overrides carry forward while the overridden risk is unchanged. check_revision
    # guarantees any risk that differs from the previous build is listed in `changes`, so a risk
    # absent from `changes` still holds exactly the values the auditor overrode. A risk changed
    # again keeps an override only if the new change entry declares one.
    st = state or {}
    if "overrides" in st:
        prev_over = st["overrides"]
    else:  # state written before overrides were stored: recover them from the change notes
        prev_over = {rid: ["likelihood", "impact"] for rid, n in st.get("change_notes", {}).items()
                     if n.startswith("Auditor override")}
    overrides = {}
    for rid, f in prev_over.items():
        if rid not in changes:
            overrides[rid] = sorted(f)
    for rid, ch in changes.items():
        if ch.get("override"):
            overrides[rid] = sorted(set(ch.get("fields", [])) | set(prev_over.get(rid, [])))

    kept, dropped, warnings = [], [], []
    for r in risks:
        over = set(overrides.get(r["risk_id"], []))
        errs, drop, comp = check_risk(r, ctx, method, over)
        if drop:
            dropped.append((r, drop))
            continue
        errors += errs
        if comp:
            kept.append((r, comp))
            for f in PROSE + ("likelihood", "impact"):
                t = r[f] if f in PROSE else r[f].get("justification", "")
                warnings += prose_warnings(r["risk_id"], f, t)
    if errors:
        print(f"{len(errors)} ERROR(S); nothing written:")
        for e in errors:
            print(" -", e)
        sys.exit(1)

    now = datetime.datetime.now().isoformat(timespec="seconds")
    rejected = {k for k, v in decisions.items() if v["decision"] == "reject"}
    prev_risks = (state or {}).get("risks", {})
    # notes on auditor-requested changes persist across later rebuilds
    change_notes = dict((state or {}).get("change_notes", {}))
    if mode == "revision":
        cur = {r["risk_id"]: r for r in risks}
        for rid, ch in changes.items():
            before, now_r, det = prev_risks.get(rid, {}), cur.get(rid, {}), []
            if not before:
                label = "Auditor override" if ch.get("override") else "Added at the auditor's request"
                change_notes[rid] = (f"{label} (revision {rev_n}): new risk, likelihood base "
                                     f"{now_r['likelihood'].get('base')}, impact {now_r['impact'].get('score')}. "
                                     f"Requested in general comments. Note: \"{cell(ch.get('note', ''))}\"")
                continue
            for f in ch["fields"]:
                if f == "likelihood":
                    det.append(f"likelihood base {before.get('likelihood', {}).get('base')} → {now_r['likelihood'].get('base')}")
                elif f == "impact":
                    det.append(f"impact {before.get('impact', {}).get('score')} → {now_r['impact'].get('score')}")
                else:
                    det.append(f"{f} {'added' if not before else 'reworded'}")
            label = "Auditor override" if ch.get("override") else "Changed at the auditor's request"
            change_notes[rid] = (f"{label} (revision {rev_n}): {'; '.join(det)}. "
                                 f"Decision: \"{decisions.get(rid, {}).get('comment', '') or 'see general comments'}\"")
    rows = []
    for r, c in kept:
        b = c["band"]
        rows.append({"risk_id": r["risk_id"], "title": r["title"],
                     "L": f"{c['L']} {method.L[c['L']]}", "I": f"{c['I']} {method.I[c['I']]['label']}",
                     "score": c["score"], "band": f"{b['band']} ({b['rag']})" if b and b.get("rag") else (b["band"] if b else "n/a")})

    A = docs["analytics"]
    out = [f"# Procurement audit: risk register ({version})", "",
           "_Risk indicators to investigate, not findings. Every figure is filled from analytics.json; "
           "every score comes from the council's own scoring method._", "",
           "## Header", "",
           f"- **Version:** {version}, generated {now} by `build_register.py`.",
           "- **Inputs:** " + ", ".join(f"`{p.name}` {sha(p)}" for p in paths.values()) + ".",
           f"- **Spend window:** {A.get('window', {}).get('start')} to {A.get('window', {}).get('end')}; "
           f"annualised figures are labelled \"{A.get('window', {}).get('annualisation_label', 'annualised estimate')}\"."]
    if method.fallback:
        out.append("- **Scoring method: FALLBACK.** history.json reports no usable council method, so this register "
                   "uses likelihood and impact 1–5 (Very low … Very high), score = likelihood × impact, and no bands.")
    else:
        out += ["- **Scoring method:** the council's Risk Management Strategy 2024–2027 as extracted into history.json: "
                "likelihood " + ", ".join(f"{k} {v}" for k, v in sorted(method.L.items())) + "; impact "
                + ", ".join(f"{k} {v['label']}" for k, v in sorted(method.I.items())) + "; score and matrix label from "
                "the 5×5 matrix; band, escalation and response from the RAG table.",
                "- **Level rated:** current (actual) level, i.e. likelihood and impact given controls as the data "
                "shows them. The papers name this level Actual / Current (see the discrepancies below)."]
        if method.conflicts:
            out += ["- **Conflicting thresholds in the scoring method (one used, the other marked):**"]
            out += [f"  - {c['topic']}: used {c['used']}; marked: {c['marked']}." for c in method.conflicts]
    out += ["- **Likelihood rubric:** base L1–L4 checked against the cited metrics (L1 " + CRITERIA["L1"] + "; L2 "
            + CRITERIA["L2"] + "; L3 " + CRITERIA["L3"] + "; L4 " + CRITERIA["L4"] + "). Routine contexts: tag(s) "
            + ", ".join(sorted(ROUTINE_TAGS)) + "; population list, not an indicator: "
            + ", ".join(sorted(POPULATION_TESTS)) + ". Likelihood 5 is reached only through a repeat-finding uplift.",
            "- **Repeat finding:** +1 likelihood when an audit on the same theme has an adverse opinion. The papers "
            "don't define the opinion levels; this register treats " + ", ".join(f'"{o}"' for o in sorted(ADVERSE_OPINIONS))
            + " as adverse."]
    discs = docs["history"].get("discrepancies") or []
    if discs:
        out += ["- **Discrepancies recorded in history.json:** " + "; ".join(
            f"{x['id']}: {x['description'].split('. ')[0].rstrip('.')}" for x in discs) + "."]
    revision_line = (state or {}).get("revision_line") if mode == "same" else None
    if mode == "revision":
        parts = []
        for rid, ch in sorted(changes.items()):
            what = ("added (new risk requested in general comments)" if rid not in prev_risks
                    else f"changed ({', '.join(ch['fields'])})")
            parts.append(f"{rid} {what}" + (" — auditor override" if ch.get("override") else ""))
        new_rej = sorted(k for k, v in decisions.items() if v["decision"] == "reject"
                         and (state or {}).get("decisions_applied", {}).get(k) != v)
        parts += [f"{k} rejected" for k in new_rej]
        revision_line = (f"- **Revision {rev_n}:** applies the auditor's decisions in auditor-comments.md: "
                         + ("; ".join(parts) if parts else "decisions recorded, no rating changes") + ". Nothing else changed.")
    if revision_line:
        out.append(revision_line)
    if warnings:
        out += ["- **Builder warnings:**"] + [f"  - {w}" for w in warnings]

    out += ["", "## Summary", "",
            "| Risk | Title | Likelihood | Impact | Score | Band (RAG table) | Matrix label | Auditor |",
            "|---|---|---|---|---|---|---|---|"]
    for row, (r, c) in zip(rows, kept):
        dec = decisions.get(r["risk_id"], {}).get("decision") or "undecided"
        out.append(f"| {row['risk_id']} | {cell(row['title'])} | {row['L']} | {row['I']} | {row['score']} | "
                   f"{cell(row['band'])} | {c['matrix_label'] or 'n/a'} | {dec} |")

    for section, items in (("Risks", [(r, c) for r, c in kept if r["risk_id"] not in rejected]),
                           ("Rejected by the auditor (out of scope)", [(r, c) for r, c in kept if r["risk_id"] in rejected])):
        if not items:
            continue
        out += ["", f"## {section}"]
        for r, c in items:
            rid, lk, im = r["risk_id"], r["likelihood"], r["impact"]
            b = c["band"]
            rule_txt = ", ".join(f"{x} ({ctx.rules[x]['clause']})" for x in r["rule_ids"])
            up = ""
            if c["uplift"]:
                h = ctx.hist[lk["uplift"]["history_id"]]
                op = h.get("opinion") or h.get("report_opinion") or h.get("implementation_progress")
                up = (f" Base {c['base']} ({lk['criterion']}) **+1 repeat finding** "
                      f"({h['id']} \"{h.get('title')}\", \"{op}\"): {ctx.render(lk['uplift'].get('justification', ''))}")
            crit_txt = ""
            if im["basis"] in IMPACT_BASES and not method.fallback:
                crit_txt = (method.I[c["I"]].get("criteria") or {}).get(im["basis"], "")
            esc = ""
            if b:
                esc = (f"; escalation: {str(b.get('escalation')).rstrip('.')}; "
                       f"response: {str(b.get('response')).rstrip('.')}")
            crr = ""
            if method.crr_alt and c["score"] >= method.crr_alt and not (b and "corporate risk register" in str(b.get("escalation", "")).lower()):
                crr = f" **Marked:** scores {method.crr_alt} or above, so Figure 4 would place it on the Corporate Risk Register."
            out += ["", f"### {rid}. {r['title']}", "",
                    f"- **Rules:** {rule_txt}",
                    f"- **Risk:** {ctx.render(r['statement'])}",
                    f"- **Likelihood: {c['L']} {method.L[c['L']]}** ({lk['criterion']}: {CRITERIA[lk['criterion']]}). "
                    f"{ctx.render(lk['justification'])}{up}",
                    f"- **Impact: {c['I']} {method.I[c['I']]['label']}** (basis: {im['basis']}"
                    + (f"; Table 1: \"{crit_txt}\"" if crit_txt else "") + f"). {ctx.render(im['justification'])}",
                    f"- **Score:** {c['score']}; band: {b['band'] + (' (' + b['rag'] + ')' if b.get('rag') else '') if b else 'n/a'}; "
                    f"matrix label: {c['matrix_label'] or 'n/a'}{esc}.{crr}",
                    f"- **Evidence:** {ctx.render(r['evidence'])}",
                    f"- **Proposed focus:** {ctx.render(r['proposed_focus'])}"]
            if rid in change_notes:
                note = change_notes[rid]
                label, rest = note.split(":", 1)
                out.append(f"- **{label}:**{rest}")
            if c["figures"]:
                seen, fig = set(), []
                for p, v in c["figures"]:
                    if p not in seen:
                        seen.add(p)
                        fig.append(f"{v} ← `{p}`")
                out.append("- **Figures:** " + "; ".join(fig))

    if dropped:
        out += ["", "## Excluded: no resolvable citation", "", "| Risk | Title | Reason |", "|---|---|---|"]
        out += [f"| {r.get('risk_id')} | {cell(r.get('title', ''))} | {cell(why)} |" for r, why in dropped]

    linked = {x for r, _ in kept for x in r["rule_ids"]}
    unlinked = [x for x in ctx.rules if x not in linked]
    out += ["", "## Rules not linked to any rated risk", "",
            f"{len(unlinked)} of {len(ctx.rules)}: " + (", ".join(unlinked) if unlinked else "none") + "."]

    out += ["", "## Auditor decisions", "",
            "Record decisions in `outputs/auditor-comments.md` (`approve`, `reject` or `change` per risk, with a "
            "comment). The risk-assessor is then re-run and the next register is a revision that applies them and "
            "changes nothing else.", "", "| Risk | Decision | Comment |", "|---|---|---|"]
    for r, _ in kept:
        dd = decisions.get(r["risk_id"], {})
        out.append(f"| {r['risk_id']} | {dd.get('decision') or 'undecided'} | {cell(dd.get('comment', ''))} |")

    register_p.write_text("\n".join(out) + "\n", encoding="utf-8")
    write_comments(comments_p, version, rows, decisions, general, {r["risk_id"] for r, _ in kept})
    new_state = {"version": version, "revision_number": rev_n, "generated_at": now,
                 "risks": {r["risk_id"]: r for r in risks},
                 "decisions_applied": {k: v for k, v in decisions.items() if v["decision"]} if mode != "draft" else {},
                 "general_comments": general if mode != "draft" else "",
                 "change_notes": change_notes,
                 "revision_line": revision_line,
                 "overrides": overrides}
    state_p.write_text(json.dumps(new_state, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"{version}: {len(kept)} risk(s) rated, {len(dropped)} excluded (no resolvable citation), "
          f"{len(rejected & {r['risk_id'] for r, _ in kept})} rejected by the auditor, {len(warnings)} warning(s).")
    for w in warnings:
        print("WARNING:", w)
    for r, why in dropped:
        print(f"EXCLUDED {r.get('risk_id')}: {why}")
    print(f"Wrote {register_p}, {comments_p}")


if __name__ == "__main__":
    main()
