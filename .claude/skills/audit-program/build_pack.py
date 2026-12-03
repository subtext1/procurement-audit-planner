"""Build the audit planning pack from the planner's judgments in outputs/audit-plan.json.

Usage:
    .venv/bin/python .claude/skills/audit-program/build_pack.py [--dir OUTPUTS_DIR] [--gate]

OUTPUTS_DIR (default: outputs) holds risk-ratings.json, risk-register.md,
auditor-comments.md, .risk-register-state.json, analytics.json, history.json,
rules.json, analytics-full/ and audit-plan.json. It receives planning-memo.md,
risk-control-matrix.md, audit-program.md, samples/T-*.csv and pack-figures.json.

The planner judges; this script computes. It:
  - computes the approved scope from auditor-comments.md and risk-ratings.json
    (scores recomputed with build_register.py, so they match the register) and
    fails if the register is not a revision, is stale against risk-ratings.json
    or auditor-comments.md, or any register risk is undecided (--gate runs only
    this check and writes nothing);
  - checks audit-plan.json covers exactly the approved risks, every control
    cites a rule, every test cites a rule or a metric, every control has a
    test, and every rule in rules.json is cited by an approved risk, a control
    or a test, or listed as not tested with a reason;
  - resolves every citation and fills every {{$.path}} from analytics.json;
    a typed figure or non-indicator word in any text is an error;
  - sizes each sample from the risk's score (fixed table below), draws it
    deterministically from analytics-full/, verifies every transaction exists in
    analytics-full/spend_clean.csv, and writes samples/<test_id>.csv;
  - renders the three documents and writes pack-figures.json with every figure
    it computed itself.
  - numbers each pack: v1 on the first successful build, then +1 whenever
    anything the build reads has changed (plan, register, inputs,
    analytics-full/, either builder); an identical rebuild keeps its number.
    The version is in every document title and pack-figures.json, with a
    sha256 of each document and sample file, and the history in .pack-state.json.
Exit 1 (nothing written) on any error; a failed build never uses up a version.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("build_register", HERE.parent / "risk-assessment" / "build_register.py")
br = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(br)

# ---- conventions (stated in the memo) ----------------------------------------
SAMPLE_SIZE = ((15, 25), (10, 15), (5, 10), (1, 5))   # (minimum score, items per test)
SPEND = "spend_clean.csv"
OPS = ("eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte")
METHODS = ("top", "systematic")
MEMO_FIELDS = ("objective", "background", "approach", "limitations")
CTRL_ID = re.compile(r"^C-(\d{2,})-(\d{1,2})$")
TEST_ID = re.compile(r"^T-(\d{2,})-(\d{1,2})$")
IDS = re.compile(r"\b(?:CPR|PBC|AUD|FU|ADV|RT|DISC|[RCT])-\d+(?:-\d+)?\b")
OP_TXT = {"eq": "=", "ne": "≠", "in": "in", "not_in": "not in", "gt": ">", "gte": "≥", "lt": "<", "lte": "≤"}


class PackError(Exception):
    pass


def sample_size(score):
    for lo, n in SAMPLE_SIZE:
        if score >= lo:
            return n
    return SAMPLE_SIZE[-1][1]


def sha(p):
    return br.sha(p)


def money(v):
    return f"£{v:,.2f}"


def num(v):
    return f"{int(v):,}"


# ---- gate ---------------------------------------------------------------------------
def load_json(p):
    if not p.is_file():
        raise PackError(f"{p} not found")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise PackError(f"{p} is not valid JSON: {e}")


def gate(d):
    """Return (scope, errors). scope = {version, approved: [...], rejected: [...], ctx}."""
    docs = {k: load_json(d / f) for k, f in (("ratings", "risk-ratings.json"), ("analytics", "analytics.json"),
                                              ("history", "history.json"), ("rules", "rules.json"))}
    state_p, comments_p, register_p = d / ".risk-register-state.json", d / "auditor-comments.md", d / "risk-register.md"
    for p in (state_p, comments_p, register_p):
        if not p.is_file():
            raise PackError(f"{p} not found: run the risk-assessor first")
    state = load_json(state_p)
    try:
        decisions, _ = br.parse_comments(comments_p)
    except br.BuildError as e:
        raise PackError(str(e))
    errors = []
    version = state.get("version", "")
    if not str(version).startswith("Revision"):
        errors.append(f"the register is '{version or 'unknown'}', not a revision: the auditor records decisions in "
                      "auditor-comments.md and the risk-assessor is re-run")
    head = register_p.read_text(encoding="utf-8").splitlines()[:1]
    if not head or f"({version})" not in head[0]:
        errors.append(f"risk-register.md header does not match the builder state ({version}): re-run the risk-assessor")
    ratings = {r.get("risk_id"): r for r in docs["ratings"].get("risks", [])}
    if ratings != state.get("risks", {}):
        errors.append("risk-ratings.json has changed since the register was built: re-run the risk-assessor")
    recorded = {k: v for k, v in decisions.items() if v["decision"]}
    if recorded != state.get("decisions_applied", {}):
        changed = sorted(set(recorded) ^ set(state.get("decisions_applied", {}))
                         | {k for k in recorded if state.get("decisions_applied", {}).get(k) != recorded[k]})
        errors.append("auditor-comments.md holds decisions the register does not reflect yet ("
                      + ", ".join(changed) + "): re-run the risk-assessor")

    try:
        ctx = br.Ctx(docs["analytics"], docs["history"], docs["rules"])
        method = br.Method(docs["history"])
    except (br.BuildError, KeyError, TypeError) as e:
        raise PackError(f"malformed input: {e}")
    overrides = state.get("overrides", {})
    approved, rejected = [], []
    for rid, r in ratings.items():
        errs, drop, comp = br.check_risk(r, ctx, method, set(overrides.get(rid, [])))
        if drop:
            continue  # excluded from the register: never decided, never in scope
        if errs:
            errors += [f"register risk no longer builds: {e}" for e in errs]
            continue
        dec = decisions.get(rid, {}).get("decision", "")
        b = comp["band"]
        row = {"risk_id": rid, "title": r["title"], "rule_ids": r["rule_ids"],
               "L": comp["L"], "L_label": method.L[comp["L"]], "I": comp["I"], "I_label": method.I[comp["I"]]["label"],
               "score": comp["score"],
               "band": (f"{b['band']} ({b['rag']})" if b.get("rag") else b["band"]) if b else "n/a",
               "comment": decisions.get(rid, {}).get("comment", "")}
        if dec == "approve":
            row["sample_size"] = sample_size(comp["score"])
            approved.append(row)
        elif dec == "reject":
            rejected.append(row)
        elif dec == "change":
            errors.append(f"{rid}: decision 'change': the auditor must approve or reject the revised rating")
        else:
            errors.append(f"{rid}: undecided in auditor-comments.md")
    if not approved and not errors:
        errors.append("no risk is approved: nothing to plan")
    return {"version": version, "approved": approved, "rejected": rejected, "ctx": ctx, "docs": docs}, errors


# ---- text checks ----------------------------------------------------------------------
def text_errors(ctx, where, text, need=()):
    """Citations and placeholders resolve; no typed figure or banned word; `need` = citation kinds, one required."""
    errs = []
    if not isinstance(text, str) or not text.strip():
        return [f"{where}: empty or not text"]
    ok, bad = ctx.citations(text)
    _, pbad = ctx.placeholders(text)
    errs += [f"{where}: unresolved citation {b}" for b in bad]
    errs += [f"{where}: unresolved placeholder {b}" for b in pbad]
    if need and not any(k in need for k, _ in ok):
        errs.append(f"{where}: cites no " + " or ".join(f"[{k}:...]" for k in need))
    bare = br.PH.sub("", text)
    for kind, val, s, e in reversed(br.find_tags(bare)):
        bare = bare[:s] + bare[e:]
    bare = IDS.sub("", bare)
    errs += [f"{where}: typed figure \"{m.group(0)}\"; use a {{{{$.path}}}} placeholder or words"
             for m in br.TYPED.finditer(bare)]
    errs += [f"{where}: \"{m.group(0)}\" is not indicator language" for m in br.BANNED.finditer(bare)]
    return errs


def cited(ctx, text, kind):
    return {v for k, v in ctx.citations(text or "")[0] if k == kind}


# ---- sampling ---------------------------------------------------------------------------
class Data:
    def __init__(self, full):
        self.full, self.cache = full, {}
        p = full / SPEND
        if not p.is_file():
            raise PackError(f"{p} not found")
        self.spend = pd.read_csv(p, low_memory=False)
        if "row_id" not in self.spend or self.spend["row_id"].duplicated().any():
            raise PackError(f"{p}: row_id missing or not unique")
        self.spend = self.spend.set_index("row_id", drop=False)
        self.spend.index.name = None  # keep 'row_id' unambiguous as a column for sorting

    def table(self, name):
        if name not in self.cache:
            p = self.full / name
            if Path(name).name != name or p.suffix != ".csv" or not p.is_file():
                raise KeyError(f"'{name}' is not a CSV in analytics-full/")
            df = self.spend.reset_index(drop=True) if name == SPEND else pd.read_csv(p, low_memory=False)
            if "row_id" not in df and "row_ids" not in df:
                raise KeyError(f"'{name}' has no row_id or row_ids column, so its items can't be traced to transactions")
            self.cache[name] = df
        return self.cache[name]


def apply_filter(df, flt):
    mask = pd.Series(True, index=df.index)
    for f in flt or []:
        col, op, val = f.get("column"), f.get("op"), f.get("value")
        if col not in df:
            raise KeyError(f"filter column '{col}' not in file (columns: {', '.join(df.columns)})")
        if op not in OPS:
            raise KeyError(f"filter op '{op}' must be one of {', '.join(OPS)}")
        s = df[col]
        if op in ("in", "not_in"):
            if not isinstance(val, list):
                raise KeyError(f"filter '{op}' on '{col}' needs a list value")
            m = s.isin(val)
            mask &= m if op == "in" else ~m
        elif op in ("eq", "ne"):
            m = s == val
            mask &= m if op == "eq" else ~m
        else:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not pd.api.types.is_numeric_dtype(s):
                raise KeyError(f"filter '{op}' on '{col}' needs a numeric column and value")
            mask &= {"gt": s > val, "gte": s >= val, "lt": s < val, "lte": s <= val}[op]
    return df[mask]


def draw(data, sample, n):
    """Return (population_size, items_df, transactions_df)."""
    df = data.table(sample.get("source"))
    pop = apply_filter(df, sample.get("filter"))
    sort = sample.get("sort") or []
    if not sort:
        raise KeyError("sort is required (it decides which items come first)")
    cols, asc = [], []
    for s in sort:
        if s.get("column") not in df:
            raise KeyError(f"sort column '{s.get('column')}' not in file")
        if s.get("order") not in ("asc", "desc"):
            raise KeyError("sort order must be 'asc' or 'desc'")
        cols.append(s["column"]); asc.append(s["order"] == "asc")
    # stable sort; ties keep file order, so the draw is deterministic
    pop = pop.sort_values(cols, ascending=asc, kind="mergesort", na_position="last")
    method = sample.get("method")
    if method not in METHODS:
        raise KeyError(f"method must be one of {', '.join(METHODS)}")
    if len(pop) <= n:
        items = pop
    elif method == "top":
        items = pop.iloc[:n]
    else:
        step = len(pop) // n
        items = pop.iloc[[i * step for i in range(n)]]
    rpi = sample.get("rows_per_item", "all")
    if not (rpi == "all" or (isinstance(rpi, int) and not isinstance(rpi, bool) and rpi >= 1)):
        raise KeyError("rows_per_item must be 'all' or a whole number ≥ 1")
    rows, missing, mismatched = [], [], []
    for rank, (idx, it) in enumerate(items.iterrows(), start=1):
        ids = [it["row_id"]] if "row_id" in items else [x for x in str(it["row_ids"]).split(";") if x]
        found = [i for i in ids if i in data.spend.index]
        missing += [i for i in ids if i not in data.spend.index]
        tx = data.spend.loc[found]
        if "row_id" in items and "amount" in items and found and round(float(tx["net_amount"].iloc[0]), 2) != round(float(it["amount"]), 2):
            mismatched.append(it["row_id"])
        if rpi != "all":
            tx = tx.sort_values(["net_amount", "row_id"], ascending=[False, True], kind="mergesort").iloc[:rpi]
        for _, t in tx.iterrows():
            rows.append({"item_no": rank, "item_ref": f"{sample['source']} line {idx + 2}",
                         "item_key": f"{items.columns[0]}={it[items.columns[0]]}",
                         **{c: t[c] for c in data.spend.columns}})
    if missing:
        raise KeyError(f"{len(missing)} sampled transaction(s) not in {SPEND}, e.g. {missing[:3]}")
    if mismatched:
        raise KeyError(f"amount in {sample['source']} differs from {SPEND} for {mismatched[:3]}")
    return len(pop), items, pd.DataFrame(rows)


# ---- plan checks ----------------------------------------------------------------------------
def check_plan(plan, scope, data):
    ctx = scope["ctx"]
    errors, results = [], {}
    if plan.get("register_version") != scope["version"]:
        errors.append(f"audit-plan.json register_version {plan.get('register_version')!r} must be "
                      f"{scope['version']!r}: rebuild the plan on the current register")
    memo = plan.get("memo") or {}
    for f in MEMO_FIELDS:
        errors += text_errors(ctx, f"memo.{f}", memo.get(f))
    approved = {r["risk_id"]: r for r in scope["approved"]}
    rejected = {r["risk_id"] for r in scope["rejected"]}
    prisks = plan.get("risks")
    if not isinstance(prisks, list):
        return ["audit-plan.json: 'risks' must be a list"], results
    seen = {}
    for pr in prisks:
        rid = pr.get("risk_id")
        if rid in seen:
            errors.append(f"{rid}: listed twice in audit-plan.json")
        seen[rid] = pr
        if rid in rejected:
            errors.append(f"{rid}: rejected by the auditor; it must not be in the plan")
        elif rid not in approved:
            errors.append(f"{rid}: not an approved risk in the register")
    for rid in approved:
        if rid not in seen:
            errors.append(f"{rid}: approved by the auditor but missing from audit-plan.json")

    all_ctrl, all_test = set(), set()
    for rid, pr in seen.items():
        if rid not in approved:
            continue
        sc, num_ = approved[rid], rid.split("-")[1]
        ctrls, tests = pr.get("controls") or [], pr.get("tests") or []
        if not ctrls:
            errors.append(f"{rid}: no expected controls")
        if not tests:
            errors.append(f"{rid}: no test steps")
        cids = {}
        for c in ctrls:
            cid = c.get("control_id")
            m = CTRL_ID.match(str(cid))
            if not m or m.group(1) != num_:
                errors.append(f"{rid}: control_id {cid!r} must be C-{num_}-<n>")
            if cid in all_ctrl:
                errors.append(f"{cid}: duplicate control_id")
            all_ctrl.add(cid); cids[cid] = c
            errors += text_errors(ctx, f"{cid}", c.get("description"), need=("rule",))
        tested = set()
        for t in tests:
            tid = t.get("test_id")
            m = TEST_ID.match(str(tid))
            if not m or m.group(1) != num_:
                errors.append(f"{rid}: test_id {tid!r} must be T-{num_}-<n>")
            if tid in all_test:
                errors.append(f"{tid}: duplicate test_id")
            all_test.add(tid)
            errors += text_errors(ctx, f"{tid} step", t.get("step"), need=("rule", "metric"))
            tc = t.get("control_ids") or []
            if not tc:
                errors.append(f"{tid}: control_ids empty: say which control the test tests")
            for c in tc:
                if c not in cids:
                    errors.append(f"{tid}: control {c} is not a control of {rid}")
                tested.add(c)
            pbc = t.get("pbc")
            if not isinstance(pbc, list) or not pbc:
                errors.append(f"{tid}: pbc must list the items the test needs from the council")
            else:
                for i, p in enumerate(pbc):
                    errors += text_errors(ctx, f"{tid} pbc[{i}]", p)
            s = t.get("sample") or {}
            n = sc["sample_size"]
            if s.get("kind") == "data":
                errors += text_errors(ctx, f"{tid} sample.rationale", s.get("rationale"))
                try:
                    pop_n, items, tx = draw(data, s, n)
                    if pop_n == 0:
                        raise KeyError("the filter leaves no items to sample")
                    results[tid] = {"n": n, "population": pop_n, "items": len(items), "tx": tx}
                except KeyError as e:
                    errors.append(f"{tid} sample: {e.args[0] if e.args else e}")
            elif s.get("kind") == "pbc":
                errors += text_errors(ctx, f"{tid} sample.population", s.get("population"))
                results[tid] = {"n": n, "population": None, "items": None, "tx": None}
            else:
                errors.append(f"{tid}: sample.kind must be 'data' or 'pbc'")
        for cid in cids:
            if cid not in tested:
                errors.append(f"{cid}: no test step tests this control")

    # rule accounting
    rules = list(ctx.rules)
    by = {x: [] for x in rules}
    for rid, sc in approved.items():
        for x in sc["rule_ids"]:
            by.setdefault(x, []).append(rid)
    for rid, pr in seen.items():
        if rid not in approved:
            continue
        for c in pr.get("controls") or []:
            for x in cited(ctx, c.get("description"), "rule"):
                by.setdefault(x, []).append(c.get("control_id"))
        for t in pr.get("tests") or []:
            for x in cited(ctx, t.get("step"), "rule"):
                by.setdefault(x, []).append(t.get("test_id"))
    nt = {}
    for e in plan.get("rules_not_tested") or []:
        x = e.get("rule_id")
        if x not in ctx.rules:
            errors.append(f"rules_not_tested: {x!r} not in rules.json")
        elif x in nt:
            errors.append(f"rules_not_tested: {x} listed twice")
        else:
            nt[x] = e
            errors += text_errors(ctx, f"rules_not_tested {x} reason", e.get("reason"))
            if by.get(x):
                errors.append(f"rules_not_tested: {x} is cited by {', '.join(sorted(set(by[x])))}; "
                              "remove it from rules_not_tested")
    for x in rules:
        if not by.get(x) and x not in nt:
            errors.append(f"{x}: not cited by an approved risk, a control or a test, and not in rules_not_tested")
    return errors, {"samples": results, "rule_refs": by, "not_tested": nt, "plan_risks": seen}


# ---- pack version ----------------------------------------------------------------------------
STATE = ".pack-state.json"
REG_STATE = ".risk-register-state.json"


def fingerprint(d):
    """sha256 over everything a build reads: the plan, the register, the inputs, analytics-full/ and both builders."""
    h = hashlib.sha256()
    files = [d / f for f in ("audit-plan.json", "risk-ratings.json", "auditor-comments.md", REG_STATE,
                             "analytics.json", "rules.json", "history.json")]
    files += sorted((d / "analytics-full").iterdir())
    files += [Path(__file__).resolve(), HERE.parent / "risk-assessment" / "build_register.py"]
    for f in files:
        if f.is_file():
            h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def next_version(d):
    """(version, state, changed): the next number if anything the build reads changed, else the same number."""
    p = d / STATE
    state = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"pack_version": 0, "builds": []}
    fp = fingerprint(d)
    if state.get("fingerprint") == fp and state.get("pack_version"):
        return state["pack_version"], state, fp, False
    return state.get("pack_version", 0) + 1, state, fp, True


# ---- render ------------------------------------------------------------------------------------
class Figures:
    def __init__(self):
        self.items, self.placeholders = [], {}

    def add(self, fid, value, display, where, basis):
        self.items.append({"id": fid, "value": value, "display": display, "where": where, "basis": basis})
        return display


def render(text, ctx, figs):
    for p in br.PH.findall(text or ""):
        figs.placeholders[p] = {"value": br.metric(ctx.analytics, p), "display": br.fmt(p, br.metric(ctx.analytics, p))}
    return ctx.render(text)


def describe_sample(s):
    parts = [f"`{s['source']}`"]
    if s.get("filter"):
        parts.append("where " + " and ".join(
            f"{f['column']} {OP_TXT[f['op']]} {', '.join(map(str, f['value'])) if isinstance(f['value'], list) else f['value']}"
            for f in s["filter"]))
    parts.append("sorted by " + ", ".join(f"{x['column']} {x['order']}" for x in s["sort"]))
    parts.append({"top": "taking the first items", "systematic": "taking every k-th item from the first"}[s["method"]])
    if s.get("rows_per_item", "all") != "all":
        parts.append(f"and the largest {s['rows_per_item']} payment(s) of each item")
    return ", ".join(parts)


def build(d, scope, plan, res, version):
    ctx, figs = scope["ctx"], Figures()
    now = datetime.datetime.now().isoformat(timespec="seconds")
    V = f"v{version}"
    A = ctx.analytics
    approved = {r["risk_id"]: r for r in scope["approved"]}
    samples = res["samples"]
    inputs = ", ".join(f"`{p.name}` {sha(p)}" for p in (d / "audit-plan.json", d / "risk-ratings.json",
                                                        d / "auditor-comments.md", d / "analytics.json", d / "rules.json"))
    head = [f"- **Pack version:** {V}, built on register {scope['version']} (history in `{STATE}`).",
            f"- **Register:** {scope['version']}; auditor decisions from `auditor-comments.md`.",
            f"- **Generated:** {now} by `build_pack.py`. **Inputs:** {inputs}.",
            f"- **Spend window:** {A.get('window', {}).get('start')} to {A.get('window', {}).get('end')}.",
            "", "_Risk indicators to investigate, not findings. Every figure is computed by `build_pack.py` or filled "
            "from analytics.json, and listed in `pack-figures.json`._"]
    # PBC numbering
    pbc_ids, pbc_users = {}, {}
    for rid in approved:
        for t in res["plan_risks"][rid]["tests"]:
            for p in t["pbc"]:
                key = " ".join(p.split()).lower()
                if key not in pbc_ids:
                    pbc_ids[key] = (f"PBC-{len(pbc_ids) + 1:02d}", p)
                pbc_users.setdefault(key, []).append(t["test_id"])

    # samples
    sdir = d / "samples"
    sdir.mkdir(exist_ok=True)
    for old in sdir.glob("T-*.csv"):
        old.unlink()
    total_tx = 0
    for tid, s in samples.items():
        rid = "R-" + TEST_ID.match(tid).group(1)
        figs.add(f"{tid}.sample_size", s["n"], num(s["n"]), "audit-program.md",
                 f"items per test for score {approved[rid]['score']} (sample size table)")
        if s["tx"] is None:
            continue
        s["tx"].insert(0, "test_id", tid)
        s["tx"].to_csv(sdir / f"{tid}.csv", index=False)
        total_tx += len(s["tx"])
        s["gbp"] = float(s["tx"]["net_amount"].sum())
        figs.add(f"{tid}.population", s["population"], num(s["population"]), "audit-program.md", "items after the filter")
        figs.add(f"{tid}.items_drawn", s["items"], num(s["items"]), "audit-program.md", "min(sample size, population)")
        figs.add(f"{tid}.transactions", len(s["tx"]), num(len(s["tx"])), "audit-program.md", f"rows in samples/{tid}.csv")
        figs.add(f"{tid}.transactions_gbp", round(s["gbp"], 2), money(s["gbp"]), "audit-program.md",
                 f"sum of net_amount in samples/{tid}.csv")
    for r in scope["approved"] + scope["rejected"]:
        for k, v in (("likelihood", r["L"]), ("impact", r["I"]), ("score", r["score"])):
            figs.add(f"{r['risk_id']}.{k}", v, str(v), "planning-memo.md", "recomputed from risk-ratings.json by build_register.py")
    n_tests = sum(len(res["plan_risks"][rid]["tests"]) for rid in approved)
    n_ctrl = sum(len(res["plan_risks"][rid]["controls"]) for rid in approved)
    n_data = sum(1 for s in samples.values() if s["tx"] is not None)
    for fid, v in (("pack.risks_in_scope", len(approved)), ("pack.risks_rejected", len(scope["rejected"])),
                   ("pack.controls", n_ctrl), ("pack.tests", n_tests), ("pack.data_samples", n_data),
                   ("pack.sampled_transactions", total_tx), ("pack.pbc_items", len(pbc_ids)),
                   ("pack.rules", len(ctx.rules)), ("pack.rules_not_tested", len(res["not_tested"])),
                   ("pack.rules_cited", len(ctx.rules) - len(res["not_tested"]))):
        figs.add(fid, v, num(v), "planning-memo.md", "count")

    # ---- planning-memo.md
    memo = plan["memo"]
    m = [f"# Procurement audit: planning memo ({V})", ""] + head + [
        "", "## Objective", "", render(memo["objective"], ctx, figs),
        "", "## Background", "", render(memo["background"], ctx, figs),
        "", "## Scope", "",
        f"{num(len(approved))} risk(s) approved by the auditor are in scope; {num(len(scope['rejected']))} rejected "
        f"risk(s) are out of scope. The programme has {num(n_ctrl)} expected control(s), {num(n_tests)} test step(s) "
        f"and {num(n_data)} data sample(s) covering {num(total_tx)} transaction(s).", "",
        "| Risk | Title | Likelihood | Impact | Score | Band | Tests | Items per test |", "|---|---|---|---|---|---|---|---|"]
    for rid, r in approved.items():
        m.append(f"| {rid} | {br.cell(r['title'])} | {r['L']} {r['L_label']} | {r['I']} {r['I_label']} | {r['score']} | "
                 f"{br.cell(r['band'])} | {', '.join(t['test_id'] for t in res['plan_risks'][rid]['tests'])} | {r['sample_size']} |")
    if scope["rejected"]:
        m += ["", "**Out of scope (rejected by the auditor):**", "", "| Risk | Title | Score | Band | Auditor's comment |",
              "|---|---|---|---|---|"]
        m += [f"| {r['risk_id']} | {br.cell(r['title'])} | {r['score']} | {br.cell(r['band'])} | {br.cell(r['comment']) or '—'} |"
              for r in scope["rejected"]]
    m += ["", "## Approach", "", render(memo["approach"], ctx, figs),
          "", "### Sampling", "",
          "Samples are targeted at the flagged items, not random. Each test's sample size comes from its risk's score: "
          + "; ".join(f"score {lo} or more: {n} items" for lo, n in SAMPLE_SIZE) + ". An item is one row of the "
          "source list (a payment, a cluster, a duplicate set or a supplier); all its payments are pulled unless the "
          "test says otherwise. Items are drawn by a fixed filter and sort with ties kept in file order, so the "
          "draw is reproducible; where fewer items are flagged than the size, all are taken. Every sampled "
          f"transaction was checked against `{SPEND}` and is listed in `samples/<test>.csv`.",
          "", "## Limitations", "", render(memo["limitations"], ctx, figs),
          "", "## Rule coverage", "",
          f"{num(len(ctx.rules) - len(res['not_tested']))} of {num(len(ctx.rules))} rules in rules.json are cited by an "
          f"approved risk, a control or a test; {num(len(res['not_tested']))} are not tested, each with a reason "
          "(see the audit programme)."]
    # ---- risk-control-matrix.md
    x = [f"# Procurement audit: risk and control matrix ({V})", ""] + head + [
        "", "| Risk | Score | Expected control | Rules | Tested by |", "|---|---|---|---|---|"]
    for rid, r in approved.items():
        pr = res["plan_risks"][rid]
        for c in pr["controls"]:
            tby = [t["test_id"] for t in pr["tests"] if c["control_id"] in t["control_ids"]]
            x.append(f"| {rid} {br.cell(r['title'])} | {r['score']} | **{c['control_id']}** "
                     f"{br.cell(render(c['description'], ctx, figs))} | "
                     f"{', '.join(sorted(cited(ctx, c['description'], 'rule')))} | {', '.join(tby)} |")
    # ---- audit-program.md
    a = [f"# Procurement audit: audit programme ({V})", ""] + head
    for rid, r in approved.items():
        pr = res["plan_risks"][rid]
        a += ["", f"## {rid}. {r['title']}", "",
              f"Score {r['score']} ({br.cell(r['band'])}); {r['sample_size']} items per test. Controls: "
              + "; ".join(f"**{c['control_id']}** {render(c['description'], ctx, figs)}" for c in pr["controls"])]
        for t in pr["tests"]:
            s, sr = t["sample"], samples[t["test_id"]]
            a += ["", f"### {t['test_id']} (tests {', '.join(t['control_ids'])})", "",
                  f"- **Step:** {render(t['step'], ctx, figs)}"]
            if s["kind"] == "data":
                a += [f"- **Sample:** {describe_sample(s)} ({render(s['rationale'], ctx, figs)}).",
                      f"- **Drawn:** {num(sr['items'])} of {num(sr['population'])} item(s), {num(len(sr['tx']))} "
                      f"transaction(s), {money(sr['gbp'])} net → `samples/{t['test_id']}.csv`"]
            else:
                a += [f"- **Sample:** {sr['n']} items from {render(s['population'], ctx, figs)}, selected on site "
                      "(no data list covers this population)."]
            a.append("- **Needs:** " + ", ".join(pbc_ids[" ".join(p.split()).lower()][0] for p in t["pbc"]))
    a += ["", "## Rules not tested", "", "| Rule | Clause | Reason |", "|---|---|---|"]
    a += [f"| {k} | {ctx.rules[k]['clause']} | {br.cell(render(v['reason'], ctx, figs))} |"
          for k, v in sorted(res["not_tested"].items(), key=lambda kv: int(kv[0].split("-")[1]))] or ["| — | — | none |"]
    a += ["", "## Rule coverage", "", "| Rule | Clause | Cited by |", "|---|---|---|"]
    for k in ctx.rules:
        refs = sorted(set(res["rule_refs"].get(k, [])))
        a.append(f"| {k} | {ctx.rules[k]['clause']} | {', '.join(refs) if refs else 'not tested'} |")
    a += ["", "## PBC list (information requested from the council)", "", "| PBC | Item | For tests |", "|---|---|---|"]
    a += [f"| {pid} | {br.cell(render(txt, ctx, figs))} | {', '.join(pbc_users[k])} |" for k, (pid, txt) in pbc_ids.items()]

    for name, lines in (("planning-memo.md", m), ("risk-control-matrix.md", x), ("audit-program.md", a)):
        (d / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    outs = [d / n for n in ("planning-memo.md", "risk-control-matrix.md", "audit-program.md")] + sorted(sdir.glob("T-*.csv"))
    (d / "pack-figures.json").write_text(json.dumps(
        {"pack_version": version, "generated_at": now, "register_version": scope["version"],
         "files": {str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest() for f in outs},
         "sample_size_table": dict(SAMPLE_SIZE),
         "computed": figs.items, "analytics_placeholders": figs.placeholders}, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8")
    return len(approved), n_tests, n_data, total_tx, len(pbc_ids)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="outputs")
    ap.add_argument("--gate", action="store_true", help="only check the auditor's decisions; write nothing")
    args = ap.parse_args()
    d = Path(args.dir)
    try:
        scope, errors = gate(d)
    except PackError as e:
        sys.exit(f"STOP: {e}")
    if errors:
        print(f"GATE CLOSED: {len(errors)} error(s); nothing written:")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    if args.gate:
        print(f"GATE OPEN: {scope['version']}; approved: {', '.join(r['risk_id'] for r in scope['approved'])}; "
              f"rejected: {', '.join(r['risk_id'] for r in scope['rejected']) or 'none'}.")
        for r in scope["approved"]:
            print(f"  {r['risk_id']} score {r['score']} → {r['sample_size']} items per test")
        return
    try:
        plan = load_json(d / "audit-plan.json")
        data = Data(d / "analytics-full")
    except PackError as e:
        sys.exit(f"STOP: {e}")
    errors, res = check_plan(plan, scope, data)
    if errors:
        print(f"{len(errors)} ERROR(S); nothing written:")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    version, state, fp, changed = next_version(d)
    n_risk, n_tests, n_data, n_tx, n_pbc = build(d, scope, plan, res, version)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    if changed:
        state.setdefault("builds", []).append({"pack_version": version, "built_at": now,
                                               "register_version": scope["version"], "fingerprint": fp})
    state.update({"pack_version": version, "fingerprint": fp, "register_version": scope["version"], "built_at": now})
    (d / STATE).write_text(json.dumps(state, indent=1), encoding="utf-8")
    print(f"PACK BUILT v{version}" + ("" if changed else " (nothing changed since the last build: same version)")
          + f" on {scope['version']}: {n_risk} risk(s) in scope, {n_tests} test(s), {n_data} data sample(s), "
          f"{n_tx} transaction(s), {n_pbc} PBC item(s).")
    print(f"Wrote {d}/planning-memo.md, risk-control-matrix.md, audit-program.md, pack-figures.json, samples/")


if __name__ == "__main__":
    main()
