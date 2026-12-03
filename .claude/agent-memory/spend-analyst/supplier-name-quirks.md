---
name: supplier-name-quirks
description: Trading-as marker shapes in spend supplier names (LTD/TA, "(T/A ...)", "T/A:") and keeping masked names out of analytics.json
metadata:
  type: feedback
---

Trading-as markers appear as ` T/A `, ` T/AS `, `(T/A ...)`, `T/A:` and glued to a suffix as `LTD/TA`. A marker regex that needs whitespace before the marker misses the `LTD/TA` form. Allow `/` and `(` before it, and strip a trailing `)` from the trading name.

**Why:** the normalised name (`LTD T A`) matched the trading-as pattern but the raw-name display regex did not, so the two disagreed.
**How to apply:** after changing either regex, compare raw-name and norm-name trading-as detection counts; they should agree.

self_check.py writes analytics.json back. Copy each top20 item before re-deriving, or helper fields such as supplier_norm leak back into the file. Keep the scan that confirms no masked (personal-title) name appears in analytics.json.
