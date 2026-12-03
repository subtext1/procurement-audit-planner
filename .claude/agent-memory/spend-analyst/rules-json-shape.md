---
name: rules-json-shape
description: rules.json quirks that affect threshold loading (type 'approval' not 'approver'; notice threshold sits on 'process' rules) and keeping analytics.json small
metadata:
  type: feedback
---

rules.json is a dict (`source`, `parameters`, `rules`, `excluded`, `notes`), not a bare array. Approval rules use `type: "approval"`, not `"approver"`, so App A bounds come in only through the `clause startswith "App A"` pattern. The "contract notice" required_action sits on `type: "process"` rules, so the notice-threshold search must not filter by type.

**Why:** a filter on type alone silently drops App A tiers or fails to find the notice threshold.
**How to apply:** when building thresholds, check `Counter(type)` first and report any difference from the agent file.

Split-purchase clusters at high tiers can hold about 100 payments. Cap the top20 `row_ids` and carry a `cluster_id` so self_check can pull the full list from split_purchases.csv. Without the cap, analytics.json grows past 200 KB.
