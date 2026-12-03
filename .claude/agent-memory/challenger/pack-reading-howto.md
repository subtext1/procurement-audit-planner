---
name: pack-reading-howto
description: Where the pack shows sample recipes, populations and PBC links, and which builder limits shape what the planner can accept
metadata:
  type: reference
---

- Sample recipe (filter, sort, rows per item) is the `**Sample:**` line under each `### T-xx-n` in audit-program.md; drawn counts are on `**Drawn:**`. Cite them as pack-figures ids (`T-xx-n.population`, `.items_drawn`, `.transactions_gbp`) from `pack-figures.json` → `computed`.
- Test-to-PBC links: `**Needs:**` lines plus the PBC table at the end of audit-program.md. PBC numbers get renumbered on every rebuild, so check the mapping again after each `PACK READY`.
- Memo caveats are in the `## Limitations` paragraph. Compare them with `analytics.json` `$.caveats[i]`.
- Builder limit: `high_value_suppliers.csv` has no row ids, so the builder can't sample it. For that population, ask for an on-site selection step instead.
- The planner's first announced version may be later than v1, because the planner rebuilds before announcing. Treat the first `PACK READY` as round 1.
- Filtering a tag out of one test can leave a control untested for that tag. Check this after each rebuild. Related: [[challenger-round-strategy]]
