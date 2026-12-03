---
name: risk-assessment
description: The method for rating procurement audit risks for West Berkshire Council. Loaded by the risk-assessor agent to turn outputs/rules.json, outputs/analytics.json and outputs/history.json into judgments in outputs/risk-ratings.json, which build_register.py (next to this file) checks and renders into outputs/risk-register.md and the auditor's decision template outputs/auditor-comments.md. Also covers the re-run after the auditor's decisions.
---

# risk-assessment

You judge; `build_register.py` computes. You write **only**
`outputs/risk-ratings.json`. You never type a figure, never do arithmetic, and
never write the register or the decision file yourself.

```
.venv/bin/python .claude/skills/risk-assessment/build_register.py
```

It reads `outputs/{risk-ratings,analytics,history,rules}.json` and writes
`outputs/risk-register.md`, `outputs/auditor-comments.md` and
`outputs/.risk-register-state.json`. Exit 1 means nothing was written: fix
every listed error in risk-ratings.json and rerun. Never edit the builder, the
outputs it writes, or the inputs.

## What the builder does with your judgments

- Resolves every citation and fills every `{{$.path}}` from analytics.json.
- Checks your likelihood criterion against the metrics you cite (rubric below)
  and any repeat-finding uplift against the cited audit's opinion.
- For a financial impact, derives the level from the council's Table 1 £ ranges
  and rejects a different score.
- Takes score, matrix label, band, escalation and response from the council's
  scoring method in history.json. Where the method conflicts with itself, it
  uses one threshold and marks the other in the header (currently: Table 4 band
  names over Figure 1 labels; the Table 4 Corporate Risk Register threshold
  over Figure 4's "score 9 or above", which is flagged per risk; the £ impact
  ranges over the overlapping % ranges). If history.json has no usable method,
  it falls back to 1–5 Very low … Very high and says so.
- **Drops** a risk whose likelihood or impact justification has no resolvable
  citation, listing it under "Excluded". Any other unresolved citation or
  placeholder is an error.
- Warns on typed figures and non-indicator words in prose. Treat every warning
  as something to fix.

## Inputs you read (aggregates only)

- `outputs/rules.json`: `rules[].rule_id`, `clause`, `type`, `required_action`, `approver`.
- `outputs/analytics.json`: `tests.<test>.status / parameters / counts /
  gbp_total / by_tag.<tag>.{count,gbp} / top20 / interpretation`, `window`,
  `tests_overlap`, `caveats`. Tests: `threshold_clustering`, `split_purchases`,
  `off_contract`, `duplicates`, `expired_notice_spend`, `spend_vs_award`,
  `high_value_suppliers`. Tags: `placement`, `general_procurement`, `grant`,
  `premises`, `agency_staff` (`split_purchases` also has `mixed`).
- `outputs/history.json`: audit ids `AUD-*`, `FU-*`, `ADV-*`; risk themes
  `RT-*`; discrepancies `DISC-*`; `gaps`; `scoring_method` (scales, matrix, bands).

Read `interpretation` and `caveats` before using a test: they say what the
indicator does not show. Never open the full lists in `analytics-full/` beyond
`.head()`.

## Which risks to rate

One risk per control theme a procurement audit would test, e.g. splitting and
threshold avoidance; spend without a published or live contract; extensions
and variations; duplicate payments; waivers and exceptions; approval at the
right level; contract records. For each, list every rule it rests on in
`rule_ids`. Consider every `threshold` and `anti-avoidance` rule; a rule with no
data test can still ground a risk (criterion L2). Don't rate a theme you can't
cite.

## risk-ratings.json

```json
{
  "generated_at": "ISO timestamp",
  "risks": [
    {
      "risk_id": "R-01",
      "title": "short noun phrase",
      "rule_ids": ["CPR-14", "CPR-80"],
      "statement": "what could go wrong, as a risk to investigate, with citations",
      "likelihood": {
        "criterion": "L3",
        "base": 3,
        "evidence": ["$.tests.split_purchases.by_tag.general_procurement.count"],
        "justification": "why, with ≥1 citation and every figure as {{$.path}}",
        "uplift": {"applied": false}
      },
      "impact": {
        "score": 3,
        "basis": "compliance",
        "financial_metric": null,
        "justification": "why, with ≥1 citation"
      },
      "evidence": "what supports the risk, with citations",
      "proposed_focus": "what the audit should test"
    }
  ],
  "revision": null
}
```

### Citations and placeholders

- `[rule:CPR-14]`: a rule_id in rules.json.
- `[metric:$.tests.duplicates.counts.same_day.sets]`: a path in analytics.json,
  in a test whose status is `run`.
- `[history:AUD-01]`: an id in history.json.
- `{{$.tests.duplicates.counts.same_day.extra_gbp}}`: replaced by the value,
  formatted by the builder (keys containing `gbp` as £, `share` as %).
- Path syntax: `$.key.key`, `[0]` for a list index, `["2,500,000+"]` for a key
  with punctuation, e.g. `$.tests.off_contract.counts.by_value_band["2,500,000+"].count`.
- **Never type a number** in any text: counts, £, %, years, "30-day". Use a
  placeholder, or words that carry no figure.

### Likelihood rubric (so two runs rate the same evidence the same way)

Pick the **highest** criterion your `evidence` paths support. `evidence` lists
the numeric analytics paths the criterion rests on. Population lists
(`high_value_suppliers`) never count as indicators. Routine context = the
`placement` tag (recurring care and education placements, which the tests flag
by design).

| Criterion | Base | Rule (checked by the builder) |
|---|---|---|
| L1 | 1 | the relevant test(s) ran and every cited indicator count is 0 |
| L2 | 2 | items flagged only in routine contexts or only by the population list, or no data test covers the rule (`evidence` empty; justify from the rule and history) |
| L3 | 3 | ≥1 cited `$.tests.<test>.by_tag.<tag>.count` > 0 with a non-routine tag |
| L4 | 4 | the L3 condition holds in ≥2 different tests bearing on the same control |

Likelihood 5 ("Certain") is reachable only through the uplift.

**Repeat-finding uplift (+1, capped at 5).** Apply it only when an audit or
follow-up in history.json on the **same theme** carries an adverse opinion
(`Limited Assurance`, `Weak`, or implementation progress `Unsatisfactory`; the
papers don't define the levels, so this is the register's stated convention):
`"uplift": {"applied": true, "history_id": "FU-02", "justification": "... [history:FU-02]"}`.
The register states the uplift explicitly. A "Reasonable" or "Substantial"
opinion is never an uplift; cite it as context instead. If no audit covers the
theme, say so in the justification. History records opinions only, not
findings, so "same theme" means the audit title covers the control you're
rating.

### Impact rubric

Use the council's Table 1 (`history.json` → `scoring_method.impact_scale`).
Choose the **one** column that fits the consequence best and set `basis`:
`financial`, `personal`, `assets`, `reputation` or `compliance`.
- `financial`: set `financial_metric` to the analytics £ path you treat as
  exposure (in-window £, not annualised, unless you say otherwise). The builder
  derives the level from the £ ranges and rejects a mismatch. Say in the
  justification that exposure is not loss.
- Other bases: pick the Table 1 level whose wording fits, and justify it with
  citations. The builder prints that level's Table 1 wording beside your score.
- For a typical procurement control risk, `compliance` (legal challenge,
  regulatory interest) is usually the fitting column.

### Language

Indicators to investigate, never findings. Don't write that the council, a
service, an officer or a supplier did anything wrong. Avoid: fraud, irregular,
non-compliant, breach, avoided, deliberate. Don't name suppliers; refer to
tests, tags and counts.

## After the gate: re-running on the auditor's decisions

The auditor writes `approve`, `reject` or `change` (with a comment) per risk in
`outputs/auditor-comments.md`, and may add free text under "General comments".
On the re-run:

1. Read every decision. Change **only** what a `change` decision (or a general
   comment asking for a new risk) requests. Leave approved and rejected risks
   exactly as they are: rejected risks stay in risk-ratings.json and the
   builder moves them to "Rejected by the auditor".
2. Add a `revision` block (number = previous revision + 1; the first revision
   is 1):

```json
"revision": {
  "number": 1,
  "changes": [
    {"risk_id": "R-02", "fields": ["impact"], "override": true,
     "note": "auditor raised impact from 3 to 4"},
    {"risk_id": "R-07", "fields": ["title", "rule_ids", "statement", "likelihood", "impact", "evidence", "proposed_focus"],
     "requested_by": "general", "note": "new risk asked for in general comments"}
  ]
}
```

   `fields` lists every top-level risk field you changed: no more, no fewer.
   Set `"override": true` when the auditor's request departs from the rubric
   or the Table 1 £ range. The builder then skips that check for the fields
   listed and marks "Auditor override" in the register, with before → after.
3. Run the builder. It fails if a `change` decision isn't applied, a risk
   changed without being asked for, the declared fields don't match the actual
   changes, or a risk was deleted. It keeps every decision in
   auditor-comments.md and writes a revision header naming what changed.

All decisions `approve`/`reject` with nothing to change still need a revision
block with `"changes": []`, so the register becomes a revision.

## Report back (under 200 words)

Version (draft or revision N), number of risks rated, excluded and rejected;
each risk's id, title, likelihood × impact = score and band; the conflicting
thresholds the header marks; any builder warnings left; then ask the auditor to
complete `outputs/auditor-comments.md`.
