"""Run the four QA checks and print one table and a verdict.

Usage: .venv/bin/python scripts/checks/run_checks.py [--outputs DIR] [--data DIR]

Verdict READY FOR SIGN-OFF only if every check prints PASS; any FAIL or ERROR
gives BLOCKED. Exit 0 or 1. Each check's failures are listed in full below
the table. Writes nothing.
"""
import datetime
import json
import subprocess
import sys
from pathlib import Path

from common import parse_args

HERE = Path(__file__).resolve().parent
CHECKS = (("quotes", "check_quotes.py"), ("numbers", "check_numbers.py"),
          ("trace", "check_trace.py"), ("samples", "check_samples.py"))


def main():
    out, data = parse_args(__doc__)
    try:
        pf = json.loads((out / "pack-figures.json").read_text(encoding="utf-8"))
        pack = f"v{pf['pack_version']} (register {pf.get('register_version')})"
    except (OSError, ValueError, KeyError):
        pack = "unknown (pack-figures.json missing or unversioned)"
    rows, details = [], []
    for name, script in CHECKS:
        p = subprocess.run([sys.executable, str(HERE / script), "--outputs", str(out), "--data", str(data)],
                           capture_output=True, text=True)
        lines = (p.stdout + p.stderr).strip().splitlines()
        last = next((l for l in reversed(lines) if l.startswith("RESULT ")), None)
        if last is None:
            result, summary = "ERROR", (lines[-1] if lines else f"exit {p.returncode}, no output")
        else:
            result, _, summary = last.split(": ", 1)[1].partition(" — ")
        fails = [l[6:] for l in lines if l.startswith("FAIL: ")]
        rows.append((name, result, len(fails), summary))
        if fails or result == "ERROR":
            details.append((name, fails or [summary]))
    blocked = any(r[1] != "PASS" for r in rows)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    print(f"QA checks on pack {pack}; outputs: {out}; run {now}")
    print()
    print("| Check | Result | Failures | Detail |")
    print("|---|---|---|---|")
    for name, result, n, summary in rows:
        print(f"| {name} | {result} | {n} | {summary.replace('|', '/')} |")
    for name, fails in details:
        print()
        print(f"{name} failures:")
        for f in fails:
            print(f" - {f}")
    print()
    n_bad = sum(r[1] != "PASS" for r in rows)
    print("VERDICT: BLOCKED" + f" ({n_bad} of {len(rows)} checks did not pass)" if blocked
          else f"VERDICT: READY FOR SIGN-OFF (all {len(rows)} checks passed)")
    sys.exit(1 if blocked else 0)


if __name__ == "__main__":
    main()
