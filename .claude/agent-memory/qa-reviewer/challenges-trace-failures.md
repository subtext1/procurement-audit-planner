---
name: challenges-trace-failures
description: How to tell a challenges.md-only trace failure from a planner trace failure, and how CHALLENGER DONE may reach QA
metadata:
  type: feedback
---

A trace failure is challenger-owned (pending, not sent to the planner mid-run) when the item line starts with `challenges.md` — either `challenges.md not found` or `challenges.md:<line>: challenge #N status 'open' is not closed (...)`. Anything else under trace goes to the planner.

**Why:** run_checks.py prints all trace items together; only the path prefix separates challenger rows from planner gaps.

**How to apply:** When trace fails, check each item's prefix. Also: the challenger may send CHALLENGER DONE only to planner and lead; the lead may relay it, and a relayed line counts. The first announced version may be v2 or later (planner can rebuild before announcing). Run on it anyway.
