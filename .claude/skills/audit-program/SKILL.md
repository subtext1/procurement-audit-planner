---
name: audit-program
description: The method for turning West Berkshire Council's auditor-approved procurement risks into an audit programme. Loaded by the planner teammate to write its judgments to outputs/audit-plan.json (expected controls citing rules, test steps citing rules or metrics, sample recipes over analytics-full/, PBC items, memo text with {{$.path}} placeholders), which build_pack.py (next to this file) checks, samples and renders into outputs/planning-memo.md, risk-control-matrix.md, audit-program.md, samples/T-*.csv and pack-figures.json. `build_pack.py --gate` is the lead's pre-check that every register risk is decided.
---

# audit-program

You judge; `build_pack.py` computes. You write **only** `outputs/audit-plan.json`.
You never type a figure, never pick transactions by hand, and never write the
memo, matrix, programme, samples or pack-figures yourself.

```
.venv/bin/python .claude/skills/audit-program/build_pack.py --gate   # scope only, writes nothing
.venv/bin/python .claude/skills/audit-program/build_pack.py          # full build
```

Exit 1 means nothing was written: fix every listed error in audit-plan.json
and rerun. If the **gate** fails (`GATE CLOSED`), stop: it is not yours to fix.
Report the errors; the auditor completes `auditor-comments.md` and the
risk-assessor is re-run. Never edit the builder, its outputs or its inputs.

## What the builder does

- **Scope.** Approved risks = those marked `approve` in `auditor-comments.md`,
  with likelihood, impact and score recomputed from `risk-ratings.json` by
  `build_register.py` (so they match the register). The gate fails if the
  register is a draft, `risk-ratings.json` or the decisions changed since the
  register was built, or any register risk is blank or still `change`.
- **Plan checks.** The plan must hold exactly the approved risks (a rejected
  risk in the plan is an error). Every control cites ≥1 `[rule:...]`; every
  test step cites ≥1 `[rule:...]` or `[metric:...]`; every control is tested
  by ≥1 test; every rule in rules.json is cited by an approved risk's
  `rule_ids`, a control or a test, **or** listed in `rules_not_tested` with a
  reason (never both). All citations and placeholders must resolve.
- **Language.** A typed figure or a non-indicator word (fraud, irregular,
  non-compliant, breach, avoided, deliberate, wrongdoing) in any text is an
  **error**. IDs (`CPR-14`, `R-01`, `C-01-1`, `T-01-1`) are fine.
- **Samples.** Size per test comes from the risk's score (you can't change it):
  score ≥15 → 25 items; 10–14 → 15; 5–9 → 10; ≤4 → 5. The builder filters
  and sorts your source list, takes `top` or `systematic` items, expands each
  item to its payments via `row_id`/`row_ids`, checks every one exists in
  `analytics-full/spend_clean.csv` (and that amounts agree), and writes
  `samples/<test_id>.csv`. If fewer items are flagged than the size, all are
  taken.
- **Outputs.** `planning-memo.md` (your memo text plus scope table, rejected
  risks with the auditor's comment, sampling method, rule coverage),
  `risk-control-matrix.md`, `audit-program.md` (tests, samples, rules not
  tested, rule coverage, ending with the numbered PBC list) and
  `pack-figures.json` (every figure the builder computed plus every placeholder
  it filled, for the QA number check).
- **Pack version.** The builder numbers each pack: `v1` on the first successful
  build, then +1 whenever anything it reads has changed (the plan, the register,
  the inputs, `analytics-full/`, either builder). A failed build uses no number
  and an identical rebuild keeps its number. The last line says
  `PACK BUILT vN …`; the version is in every document title, in
  `pack-figures.json` (`pack_version`, plus a sha256 of each document and
  sample file under `files`) and, with the build history, in
  `outputs/.pack-state.json`. The team's `PACK READY vN`, `QA vN` and
  `PLANNER DONE vN` messages use this number.

## Inputs you read (aggregates only)

- `build_pack.py --gate` output: approved risks, scores and items per test.
- `outputs/risk-register.md` / `risk-ratings.json`: each approved risk's
  `rule_ids`, statement and proposed focus.
- `outputs/rules.json`: `rules[].rule_id`, `clause`, `type`, `required_action`,
  `approver`, `evidence_source`.
- `outputs/analytics.json`: test `parameters`, `counts`, `by_tag`,
  `interpretation`, and `caveats`, which give the paths to cite.
- `analytics-full/*.csv`: **column names and `.head(3)` only**, to write
  filters and sorts. Never open or print a full list, and never pick rows yourself.

Sample sources (each has `row_id` or `row_ids`): `threshold_clustering.csv`
(one payment per item), `split_purchases.csv` (cluster), `duplicates.csv`
(set), `off_contract.csv`, `expired_notice_spend.csv`, `spend_vs_award.csv`
(supplier), `spend_clean.csv` (one payment). `high_value_suppliers.csv` has no
row ids, so it can't be sampled. Use `off_contract.csv` with a `value_band` filter instead.

## audit-plan.json

```json
{
  "generated_at": "ISO timestamp",
  "register_version": "Revision 3",
  "memo": {
    "objective": "...", "background": "... [history:AUD-03] ...",
    "approach": "...", "limitations": "... {{$.tests.off_contract.counts.suppliers}} ..."
  },
  "risks": [
    {
      "risk_id": "R-01",
      "controls": [
        {"control_id": "C-01-1",
         "description": "Orders for one requirement are aggregated and the quote or tender route chosen on the total value [rule:CPR-14] [rule:CPR-80]"}
      ],
      "tests": [
        {"test_id": "T-01-1",
         "control_ids": ["C-01-1"],
         "step": "For each sampled cluster, obtain the orders and test whether they relate to one requirement and whether the route matched the combined value [rule:CPR-14] [metric:$.tests.split_purchases.by_tag.general_procurement.count]",
         "sample": {"kind": "data", "source": "split_purchases.csv",
                    "filter": [{"column": "tag", "op": "ne", "value": "placement"}],
                    "sort": [{"column": "total", "order": "desc"}],
                    "method": "top", "rows_per_item": "all",
                    "rationale": "highest combined value first, routine placements left out"},
         "pbc": ["Purchase orders and quotations for the sampled payments"]}
      ]
    }
  ],
  "rules_not_tested": [{"rule_id": "CPR-02", "reason": "..."}]
}
```

- `register_version`: exactly the version the gate prints.
- IDs: controls `C-<risk number>-<n>`, tests `T-<risk number>-<n>` (e.g.
  `C-01-2`, `T-04-1`).
- `filter`: list ANDed; `op` one of `eq ne in not_in gt gte lt lte` (`in` and
  `not_in` take a list; `gt…lte` need a numeric column). Filter values are
  recipe parameters and may be numbers; prose may not.
- `sort`: required; list of `{column, order: asc|desc}`. Ties keep file order.
- `method`: `top` (first N after sorting: the strongest indicators) or
  `systematic` (every k-th item: spread across the list).
- `rows_per_item`: `"all"` (default) or N = the largest N payments of each
  item. Use N for supplier-level sources with many payments.
- A test whose population has no data list (e.g. the waiver register) uses
  `"sample": {"kind": "pbc", "population": "the waiver register for the spend window"}`;
  the builder states the size and the auditor selects on site.
- `pbc`: what the council must provide for this test, one short item per
  string. Identical wording across tests is merged into one PBC number.

### Citations and placeholders

As in the risk-assessment skill: `[rule:CPR-14]`, `[metric:$.tests.…]` (test
status `run`), `[history:AUD-01]`, and `{{$.path}}` into analytics.json.
**Never type a number** in text: counts, £, %, years, "30-day". Use a
placeholder, or words.

## How to plan

1. Run the gate. If it fails, stop and report.
2. Per approved risk, list the **expected controls**: what a well-run process
   would have in place, each grounded in the rules the risk rests on (use
   `required_action`, `approver`, `evidence_source`). Typically one to three per risk.
3. Per control, write **test steps** an auditor can carry out: what to obtain,
   what to compare, what result supports the control. Cite the rule and, where a
   data test drove the risk, the metric. Follow the register's proposed focus.
4. **Sample recipe**: point at the flagged list that bears on the control.
   Leave routine contexts (`placement` tag) out unless the risk is about them
   (e.g. provider choice for placements). Prefer `top` for strong-signal tests
   and `systematic` for broad coverage. Where two risks draw on the same list,
   use different filters or sorts, or say in the rationale that samples overlap.
5. **PBC items** per test: documents, registers, system reports.
6. **Rules not tested**: every remaining rule, with a one-line reason (e.g. in
   a rejected risk, a definition-like obligation, outside the spend window, or
   needs evidence the audit can't obtain). Rules of rejected risks that no
   control or test cites belong here, with the auditor's reason.
7. **Memo**: objective, background (cite history: prior audits, open actions),
   approach, limitations (the analytics caveats: Contracts Finder coverage,
   annualised estimates, three-month window). The builder adds scope, sampling
   and coverage.
8. Run the builder until it exits 0.

## Language

Indicators to investigate, never findings. Don't write that the council, a
service, an officer or a supplier did anything wrong, and don't name suppliers
in any text (sample files hold the transaction details). Write "flagged",
"indicator", "to confirm whether".

## Report back (under 150 words)

Register version; risks in scope; controls, tests, data samples and sampled
transactions (from the builder's last line); rules not tested; anything the
gate or builder could not resolve.
