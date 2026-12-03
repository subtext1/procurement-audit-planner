---
name: sample-recipe-lessons
description: How-to lessons for audit-plan.json sample recipes and prose (payment caps, value-band partitioning, digit-free wording)
metadata:
  type: feedback
---

- split_purchases.csv clusters can hold very many payments; `rows_per_item: "all"` made one test pull hundreds of transactions. Cap with a small N and say in the rationale the full cluster is in the analytics file.
- off_contract.csv is the shared population for several risks (competition, waivers, high-value awards, placements): split it by `value_band` / `primary_tag` / sort direction so the samples don't collide, and say so in the rationale.
- The builder's typed-figure check exempts only ID patterns (CPR-, R-, C-, T- etc.), so to be safe write officer titles without digits (e.g. "the chief finance officer" instead of the section-number title).
- Generating audit-plan.json from a small Python script in the scratchpad keeps the JSON valid and edits simple.

**Why:** found while building the first pack; the builder passed first time but the sample was unworkable.
**How to apply:** check `wc -l samples/*.csv` after each build before announcing.
