---
name: quoting-committee-tables
description: How to quote the committee-paper tables so verify_history.py passes first time (which text mode to quote per table, and a build-time quote pre-check)
metadata:
  type: feedback
---

Pick the extraction mode per table when quoting; mix modes across ` … ` excerpts freely (each excerpt is checked against plain OR layout on its own).

**Why:** the verifier checks each excerpt separately, and the two pdftotext modes break different tables in different ways.

**How to apply:**
- Audit appendices, matrix rows, Table 2 likelihood, Table 4 "Medium - High": use **layout**. Plain drops the dash in "Medium - High".
- Table 1 impact, Table 3 appetite (p16), sources-of-risk table (pp32-33): use **plain**. It keeps each column contiguous. Plain drops line-end hyphens ("0.01% 0.1%", "£100k £250k"), so add short layout excerpts such as "0.01% -" or "£100k -" to support the printed dash.
- Figure 4: layout splits "Six monthly -" from "Governance and"; plain gives "Six monthly Governance and Ethics Committee".
- Records that span two pages (the Table 3 levels run onto p17): use a `sources` list. The verifier accepts it.
- Build the JSON with a script whose `src()` helper checks each excerpt against the normalised page text before writing. This catches misses before the verifier runs.
- The sources-of-risk table starts on p31 (heading only); its rows are on pp32-33, not just p33.
