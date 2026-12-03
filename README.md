# Procurement Audit Planning Agent

A demonstration of how a **multi-agent architecture** can automate
procurement audits, built with [Claude Code](https://claude.com/claude-code)
and run on **real public data** from West Berkshire Council.

The architecture has four parts:

- **Specialised skills** convert the council's procurement rulebook into
  testable rules.
- **Sub-agents** analyse every payment against those rules and build an
  evidence-based risk register.
- **An agent team** works like a real audit team. A planner drafts the
  audit programme, a reviewer challenges it, and a QA specialist checks
  every quote, figure and sample.
- **Human gates** leave the decisions with a human auditor, who approves
  the risks in scope and signs off the final audit pack.

The result is a cross-checked audit planning pack in which every rating
traces back to a rule, a data metric or a past audit finding.

> **Proof of concept.** This is not an official West Berkshire Council
> project. Its outputs are **risk indicators to investigate**. They are
> not findings, and they never imply wrongdoing by the council, any
> department or any supplier.

## Why

Procurement audit planning is usually slow and based mostly on reading,
and it relies on small random samples. A sample of 25 payments out of about
15,000 will almost certainly miss the few that matter. Patterns such as
split purchases, payments just under a threshold and off-contract spend
only show up when the whole population is analysed together. This project
does that analysis, and it ties every rating to evidence.

## How it works

```
contract-rules.pdf ──(1) /extract-rules skill──► rules.json
                                                     │
          ┌──────────────────────────────────────────┴───────────┐
(2) spend-analyst sub-agent                     findings-analyst sub-agent
    spend workbooks + Contracts Finder export       committee papers
    → analytics.json                                → history.json
          └──────────────────────────┬───────────────────────────┘
(3) risk-assessor sub-agent + risk-assessment skill → risk-register.md
                                     │
(4) HUMAN GATE: the auditor approves or rejects each risk
                                     │
(5) Agent team: planner · challenger · qa-reviewer
    → planning memo, risk-control matrix, audit programme, targeted samples
                                     │
(6) HUMAN GATE: the auditor signs off the pack
```

Design principles:

- **The LLM reads and judges; Python computes every number.** No agent
  does arithmetic over the data.
- **Everything is traceable.** Quotes are checked against the source PDFs,
  every metric can be reproduced from a script, and every rating cites a
  rule, a metric or a prior audit finding.
- **Indicators, not accusations.**
- **Context discipline.** Full datasets never enter a model's context;
  agents work from aggregates and top-20 lists.
- **Missing or malformed input stops the run** and is reported. Nothing
  is made up.

The full specification is in [`CLAUDE.md`](CLAUDE.md).

### Risk indicator tests

Thresholds come from the extracted rules and are never hard-coded.

| Test | What it flags |
| --- | --- |
| `threshold_clustering` | Payments within 10% below a procurement threshold |
| `split_purchases` | Same supplier, ≥2 payments within 30 days, combined total crosses a threshold that each payment stays under |
| `off_contract` | Suppliers whose annualised spend exceeds the tender threshold with no matching published contract |
| `duplicates` | Same supplier, same amount, within 7 days |
| `expired_notice_spend` | Payments to suppliers whose every matching contract notice had already ended |
| `spend_vs_award` | Annualised spend ≥ 1.25× the published award value per year |

### QA checks (run before sign-off)

`scripts/checks/run_checks.py` runs four checks: every quote exists in
its source PDF, every figure in the pack matches the analytics outputs,
every rule traces to a risk, control and test, and every sampled
transaction exists in the spend data. Sign-off is blocked until all four
pass.

## Repository layout

```
CLAUDE.md                 full system specification
requirements.txt
.claude/
  skills/                 extract-rules, risk-assessment, audit-program (+ builder scripts)
  agents/                 spend-analyst, findings-analyst, risk-assessor, planner, challenger, qa-reviewer
  agent-memory/           per-agent how-to lessons (no evidence or data)
  settings.json           enables Claude Code agent teams
scripts/                  data cleaning, contract parsing, indicator tests, self-check
  checks/                 QA scripts
```

`data/` and `outputs/` are not in the repository (see below).

## Data

All inputs are public. Download them yourself into `data/`, which is
treated as read-only:

| Path | Source |
| --- | --- |
| `data/contract-rules.pdf` | West Berkshire Council Contract Procedure Rules (Constitution Part 8) |
| `data/spend/*.xlsx` | The council's "Expenditure over £500" monthly workbooks |
| `data/contracts.csv` | Contracts Finder export of awarded notices for "West Berkshire Council" |
| `data/committee/*.pdf` | Governance Committee papers: internal audit completed-work reports, Internal Audit Plan 2025–28, Risk Management Strategy 2024–2027 |

See `CLAUDE.md` for the exact export settings and parsing rules.

Generated outputs are excluded from the repository on purpose. They list
named suppliers next to risk indicators, which could be misread out of
context, and they include the auditor's sign-off.

## Running it

Requirements: Python 3.12, [Claude Code](https://claude.com/claude-code).

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Then, in Claude Code, in this folder:

1. `/extract-rules`: builds `outputs/rules.json`.
2. Ask Claude to run the **spend-analyst** and **findings-analyst** sub-agents.
3. Ask Claude to run the **risk-assessor**, then record your decisions in
   `outputs/auditor-comments.md` and re-run it.
4. Ask Claude to run the agent team (planner, challenger, qa-reviewer) to
   build the planning pack. Then complete the sign-off block in
   `outputs/review.md`.

The deterministic scripts can also be run directly, for example:

```bash
.venv/bin/python scripts/checks/run_checks.py
.venv/bin/python scripts/checks/tests/test_checks.py
.venv/bin/python .claude/skills/audit-program/tests/test_build_pack.py
```

## Author

Built by Li Farah.

## Licence

Released under the [MIT License](LICENSE).
