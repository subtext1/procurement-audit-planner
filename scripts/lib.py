"""Shared helpers for the spend analytics scripts.

Helpers only: supplier normalisation, threshold loading from rules.json,
explicit date parsers and file hashing. No test logic lives here.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SPEND_DIR = DATA / "spend"
CONTRACTS = DATA / "contracts.csv"
RULES = ROOT / "outputs" / "rules.json"
OUT = ROOT / "outputs"
FULL = OUT / "analytics-full"

SHEET = "Data to publish"
EXPECTED_COLS = ["Service", "Expenditure category", "Narrative", "Date",
                 "Net amount", "Supplier name"]


class StopRun(Exception):
    """Raised when input is missing or malformed: the run must stop."""


# --------------------------------------------------------------------------
# Supplier-name normalisation (used on BOTH spend and notice sides)
# --------------------------------------------------------------------------
_SUFFIX = {"LTD", "LIMITED", "PLC", "LLP"}


def norm_supplier(name) -> str:
    if name is None:
        return ""
    s = str(name).upper()
    s = s.replace("'", "").replace("’", "")
    s = re.sub(r"[^A-Z0-9]", " ", s)
    words = [w for w in s.split() if w not in _SUFFIX]
    return " ".join(words)


# --------------------------------------------------------------------------
# Individuals' names: display form for analytics.json and reports
# --------------------------------------------------------------------------
# trading-as marker preceded by whitespace, "(" or "/" (e.g. LTD/TA), then the
# trading name; trailing ')' and whitespace stripped.
_TA_RX = re.compile(r"(?i)(?<=[\s(/])(?:T/AS|T/A|TRADING AS|TA)(?=[\s:.\-])[\s:.\-]*(.+?)[\s)]*$")
_TITLES = {"MR", "MRS", "MS", "MISS", "DR", "MX"}


def supplier_ref(s_norm: str) -> str:
    """Stable short hash of the normalised supplier name."""
    return "S" + hashlib.sha256((s_norm or "").encode("utf-8")).hexdigest()[:10]


def trading_name(raw) -> str | None:
    if raw is None:
        return None
    m = _TA_RX.search(str(raw).strip())
    if m and m.group(1).strip():
        return m.group(1).strip()
    return None


def is_masked(raw) -> bool:
    """Starts with a personal title and has no trading-as marker."""
    n = norm_supplier(raw)
    first = n.split(" ", 1)[0] if n else ""
    return first in _TITLES and trading_name(raw) is None


def supplier_display(raw) -> str:
    """Trading name after a T/A marker; 'individual supplier <ref>' for a name
    starting with a personal title and no T/A marker; otherwise the raw name."""
    t = trading_name(raw)
    if t is not None:
        return t
    if is_masked(raw):
        return f"individual supplier {supplier_ref(norm_supplier(raw))}"
    return "" if raw is None else str(raw).strip()


# --------------------------------------------------------------------------
# Explicit date parsers (never auto-detect)
# --------------------------------------------------------------------------
SPEND_TEXT_FORMATS = ("%m/%d/%y", "%m/%d/%Y")


def parse_spend_date(v):
    """Datetime cell -> date. Text -> %m/%d/%y then %m/%d/%Y. Else None."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        t = v.strip()
        for fmt in SPEND_TEXT_FORMATS:
            try:
                return datetime.strptime(t, fmt).date()
            except ValueError:
                pass
    return None


def parse_dmy(v):
    """Contracts Finder D/M/Y date string -> date, blank -> None, bad -> raises."""
    if v is None or str(v).strip() == "":
        return None
    return datetime.strptime(str(v).strip(), "%d/%m/%Y").date()


# --------------------------------------------------------------------------
# File hashing
# --------------------------------------------------------------------------
def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# Thresholds from rules.json
# --------------------------------------------------------------------------
def load_rules():
    if not RULES.exists():
        raise StopRun("outputs/rules.json not found: run /extract-rules first")
    try:
        r = json.loads(RULES.read_text())
    except json.JSONDecodeError as e:
        raise StopRun(f"outputs/rules.json is malformed ({e}): run /extract-rules first")
    if not isinstance(r, dict) or "rules" not in r:
        raise StopRun("outputs/rules.json has no 'rules' array: run /extract-rules first")
    return r


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _competition(rule) -> bool:
    ra = str(rule.get("required_action") or "").lower()
    return ("quote" in ra) or ("tender" in ra)


def threshold_list(r):
    """Every distinct numeric bound in threshold/approver/anti-avoidance rules
    (plus App A clause rules, which carry the approval ladder), with
    inclusivity, citing rule_ids and whether a citing rule is
    competition-triggering (quotes/tenders)."""
    types = {"threshold", "approver", "anti-avoidance"}
    out = {}
    for x in r["rules"]:
        if not (x.get("type") in types or str(x.get("clause", "")).startswith("App A")):
            continue
        for side in ("low", "high"):
            v = x.get(f"threshold_{side}")
            if not _is_num(v):
                continue
            inc = x.get(f"{side}_inclusive")
            key = (v, side, inc)
            e = out.setdefault(key, {"value": v, "bound": side, "inclusive": inc,
                                     "rule_ids": [], "clauses": [],
                                     "competition_triggering": False})
            e["rule_ids"].append(x["rule_id"])
            e["clauses"].append(x.get("clause"))
            e["competition_triggering"] |= _competition(x)
    return sorted(out.values(), key=lambda e: (e["value"], e["bound"]))


def ladder_tiers(r):
    """Distinct lower bounds of rules with type 'threshold' or clause 'App A*'.
    Returns (active, skipped). Parameter tiers with null value are skipped."""
    params = r.get("parameters", {}) or {}
    tiers = {}
    for x in r["rules"]:
        if not (x.get("type") == "threshold" or str(x.get("clause", "")).startswith("App A")):
            continue
        low, lowp, inc = x.get("threshold_low"), x.get("threshold_low_param"), x.get("low_inclusive")
        if _is_num(low):
            key = ("num", low, inc)
        elif lowp:
            key = ("param", lowp, inc)
        else:
            continue
        e = tiers.setdefault(key, {"rule_ids": [], "clauses": []})
        e["rule_ids"].append(x["rule_id"])
        e["clauses"].append(x.get("clause"))
    active, skipped = [], []
    for (kind, v, inc), e in tiers.items():
        if kind == "num":
            active.append({"tier": f"T{v}", "value": v, "inclusive": bool(inc),
                           "rule_ids": e["rule_ids"], "clauses": sorted(set(e["clauses"]))})
        else:
            pv = (params.get(v) or {}).get("value")
            if _is_num(pv):
                active.append({"tier": v, "value": pv, "inclusive": bool(inc), "param": v,
                               "rule_ids": e["rule_ids"], "clauses": sorted(set(e["clauses"]))})
            else:
                skipped.append({"tier": v, "param": v, "inclusive": inc, "status": "skipped",
                                "reason": f"{v} has no value in rules.json; supply it with a source",
                                "rule_ids": e["rule_ids"], "clauses": sorted(set(e["clauses"]))})
    # check that a numeric value is not cited with conflicting inclusivity
    vals = {}
    for t in active:
        vals.setdefault(t["value"], set()).add(t["inclusive"])
    conflicts = [v for v, s in vals.items() if len(s) > 1]
    if conflicts:
        raise StopRun(f"rules.json gives conflicting inclusivity for ladder bound(s) {conflicts}")
    active.sort(key=lambda t: t["value"])
    return active, skipped


def _lowest_low(r, pred, label):
    cands = [x for x in r["rules"] if pred(x) and _is_num(x.get("threshold_low"))]
    if not cands:
        raise StopRun(f"no rule found for {label} in rules.json")
    v = min(x["threshold_low"] for x in cands)
    hits = [x for x in cands if x["threshold_low"] == v]
    incs = {bool(x.get("low_inclusive")) for x in hits}
    if len(incs) != 1:
        raise StopRun(f"{label}: conflicting low_inclusive for {v}")
    return {"value": v, "inclusive": incs.pop(),
            "rule_ids": [x["rule_id"] for x in hits],
            "clauses": sorted({x.get("clause") for x in hits})}


def quote_threshold(r):
    return _lowest_low(
        r, lambda x: x.get("type") == "threshold"
        and "invitations to quote" in str(x.get("required_action") or "").lower(),
        "quote threshold (type 'threshold', required_action contains 'invitations to quote')")


def notice_threshold(r):
    return _lowest_low(
        r, lambda x: "contract notice" in str(x.get("required_action") or "").lower(),
        "notice threshold (required_action contains 'contract notice')")


def value_bands(active, notice):
    """Numeric ladder bounds at or above the notice threshold -> bands."""
    bounds = sorted({t["value"] for t in active if t["value"] >= notice["value"]})
    inc = {t["value"]: t["inclusive"] for t in active}
    inc.setdefault(notice["value"], notice["inclusive"])
    if notice["value"] not in bounds:
        bounds = [notice["value"]] + bounds
    bands = []
    for i, b in enumerate(bounds):
        hi = bounds[i + 1] if i + 1 < len(bounds) else None
        bands.append({"label": f"{b:,}" + (f"-{hi:,}" if hi else "+"),
                      "low": b, "low_inclusive": inc[b],
                      "high": hi, "high_inclusive": (not inc[hi]) if hi else None})
    return bands


def band_of(amount, bands):
    for b in bands:
        lo_ok = amount >= b["low"] if b["low_inclusive"] else amount > b["low"]
        if not lo_ok:
            continue
        if b["high"] is None:
            return b["label"]
        hi_ok = amount <= b["high"] if b["high_inclusive"] else amount < b["high"]
        if hi_ok:
            return b["label"]
    return None


def under(amount, value, inclusive):
    """Payment 'under the tier'."""
    return amount < value if inclusive else amount <= value


def crosses(total, value, inclusive):
    """Combined total 'crosses the tier'."""
    return total >= value if inclusive else total > value


def above(amount, value, inclusive):
    """Annualised estimate in the band that starts at this threshold."""
    return crosses(amount, value, inclusive)
