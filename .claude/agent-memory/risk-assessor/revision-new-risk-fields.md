---
name: revision-new-risk-fields
description: For a NEW risk added in a revision block, the builder's diff includes risk_id, so `fields` must list all eight risk fields
metadata:
  type: feedback
---

When a revision adds a new risk (requested_by "general"), declare `fields` as all eight top-level fields including `risk_id`: evidence, impact, likelihood, proposed_focus, risk_id, rule_ids, statement, title. The skill's example omits `risk_id`, but the builder diffs the new risk against an empty record, so `risk_id` counts as changed.

**Why:** the builder fails if the declared fields don't match the actual diff exactly.

**How to apply:** also note that `override: true` covers every listed field, so on a new risk the register labels the whole risk "Auditor override" (impact included). Say in the report which part the auditor actually requested. Keep any auditor figure (e.g. a £ value in a requested title) out of the title and prose; put it in words. See [[prose-typed-figure-ids]].
