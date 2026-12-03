---
name: extract-rules
description: Convert the West Berkshire Council Contract Procedure Rules (data/contract-rules.pdf) into outputs/rules.json, one entry per testable rule with clause, page, scope, thresholds as printed, required action, approver, evidence source and a verified verbatim quote. Human-invoked as /extract-rules; run once per new version of the rules PDF.
---

# extract-rules

Turn `data/contract-rules.pdf` into `outputs/rules.json`. You read and judge;
`pdftotext` reads the PDF and `verify_quotes.py` checks your work. Never work
from memory of these or any other procurement rules, and never paraphrase
into `verbatim_quote`.

## The document (as seen when this skill was written)

- 15 A4 pages exported from Word. Every page ends with the footer
  `$3inav0bz.docx <page>`. pdftotext separates pages with form feeds (`\f`).
- Pages 1–10: sections 1–11 with numbered clauses (`6.16`, `7.4.1`,
  `10.7.9.2`; 141 in all). Sections 1–5 are introduction, purpose, application,
  authority and transparency; 6 is buying (thresholds, advertising,
  aggregation 6.15–6.17, tenders); 7 is exclusions/exceptions/waivers;
  8 purchasing schemes; 9 reporting; 10 entering a contract; 11 legal
  (bonds, insurance, sealing, signing).
- Page 11: **Appendix A**, delegated authority to award, four unlabelled
  value bands.
- Page 12: **Appendix B**, thresholds and mandatory processes, rows A, B1,
  B2, C, D (value band × award procedure × advertising). Page 13: its
  footnotes `*`, `**`, `***`, `****`.
- Pages 14–15: **Appendix C**, exclusions from competition, rows A–F (with
  approval required), then a closing sentence on page 15.
- Clauses run across page breaks: 1.6 (pp. 1–2), 6.15 (pp. 4–5),
  7.5 (pp. 6–7), 10.7 (pp. 8–9).
- Bullets are the private-use glyph U+F0B7 (``). The text contains curly
  quotes (`“ ” ’`), an em dash (`—`) and an en dash (`apply– full`, App B row D).

If the PDF no longer matches this description (page count, appendices,
clause count), stop and tell the auditor before going on: this skill and the
verifier's list of appendix items may need updating.

## Step 1: extract and read the text

```
mkdir -p outputs/.extract
pdftotext -enc UTF-8 data/contract-rules.pdf outputs/.extract/cpr-plain.txt
pdftotext -enc UTF-8 -layout data/contract-rules.pdf outputs/.extract/cpr-layout.txt
```

Read **all** of `cpr-layout.txt`. It keeps each clause number on the same
line as its text, which you need for the numbered sections. Its tables
(Appendices A–C) interleave the columns line by line, so **for appendix rows,
read and quote from `cpr-plain.txt`**. Plain mode reads each table cell as one
contiguous run, but it puts clause numbers on their own lines and joins
words hyphenated at a line end (`Call-` + `In)` → `CallIn)`).

If pdftotext is missing (`brew install poppler`), fails, or gives empty
text, stop and report. Delete `outputs/.extract/` when you finish.

## Step 2: classify every clause

Every one of the 141 numbered clauses and every appendix item listed below
ends up in `rules` or `excluded`. A parent clause counts as covered when one
of its sub-clauses is listed, and vice versa, but listing each sub-clause you
mean is clearer.

Appendix items, cited exactly like this in `clause`:
`App A row 1` (up to relevant Threshold), `App A row 2` (above the relevant
threshold and less than £500,000), `App A row 3` (above £500,000 and less
than £2.5million), `App A row 4` (£2.5million or more); `App B row A`,
`App B row B1`, `App B row B2`, `App B row C`, `App B row D`, `App B notes`
(page 13 footnotes); `App C row A` … `App C row F`, `App C closing`
(the "In the interests of clarity…" sentence on page 15).

**Rule** (in `rules`): an auditor could check it against a record. It has a
financial threshold, a required action (quote, tender, notice, report,
record, clause in the contract, approval) or a named approver. When one
clause or row holds several independently testable obligations (e.g. an App
B row's award procedure and its advertising requirement), make one rule per
obligation.

**Excluded** (in `excluded`, one-line reason each): definitions, background,
purpose, interpretation, "advice should be sought" text, headings, and
anything that looks like a rule but cannot be tested as written: no
observable evidence, ambiguous wording, or a soft duty ("should consider").
A group of clauses can share one entry when the reason is identical
(`"clause": ["2.1", "2.2", "2.3"]`). Never guess to make a clause testable.

**Type**: `threshold` (a value band triggers a process), `approval` (a named
role must approve), `process` (a procedural step), `record` (a document or
register must exist or be kept), or `anti-avoidance`. **6.16** ("no
artificial splitting or disaggregation…") is the anti-splitting rule: type
`anti-avoidance`. Judge whether 6.17 (repeat purchases of a similar type)
also qualifies.

## Step 3: thresholds and parameters

- Figures **exactly as printed**, as GBP integers, plus inclusive flags:
  "less than £25,000" → `threshold_high: 25000, high_inclusive: false`;
  "£25,000 or more" → `threshold_low: 25000, low_inclusive: true`;
  "Above £1,000" → `threshold_low: 1000, low_inclusive: false`;
  `£2.5million` → `2500000`. Open-ended bound → `null` with its flag `null`.
- A figure in pence (7.2, "more than £24,999.99") becomes the whole-pound
  bound it is exactly equal to at penny precision
  (`threshold_low: 25000, low_inclusive: true`), and the conversion is
  recorded in `notes`.
- **"The Threshold" has no figure in the PDF.** Clause 1.4 and App B note
  `***` define it as the Procurement Legislation thresholds, published on the
  intranet. Note `***` lists three: works and concession contracts; goods and
  services; light touch. Declare them in the top-level `parameters` object as
  `THRESHOLD_GOODS_SERVICES`, `THRESHOLD_WORKS_CONCESSIONS`,
  `THRESHOLD_LIGHT_TOUCH` with `"value": null`, and reference them from rules
  through `threshold_low_param` / `threshold_high_param` (the matching
  `threshold_low` / `threshold_high` stays `null`). **Never fill a value in
  from your own knowledge.** The auditor supplies these values later, with a
  source.
- When a clause's bound is "the Threshold" and its scope covers categories
  with different thresholds (e.g. App B row D, or row C's works vs light
  touch), make **one rule per category group**, each referencing a single
  parameter. Repeating the same `clause` and quote across those rules is fine.
- If you find any other named but unstated value, declare it the same way.

## Step 4: write outputs/rules.json

```json
{
  "source": "data/contract-rules.pdf",
  "parameters": {
    "THRESHOLD_GOODS_SERVICES": {
      "value": null,
      "unit": "GBP",
      "defined_in": "1.4",
      "page": 1,
      "description": "Procurement Legislation threshold for goods and services; figure not stated in the CPR (published on the Procurement intranet page)",
      "verbatim_quote": "“Threshold” refers to the relevant financial thresholds relating to Goods & Services, Works, Concession contracts and Light Touch contracts"
    }
  },
  "rules": [
    {
      "rule_id": "CPR-01",
      "clause": "App B row B1",
      "page": 12,
      "type": "threshold",
      "scope": ["goods_services"],
      "condition": "goods and services contract, total value exclusive of VAT £25,000 or more and less than the goods and services Threshold",
      "threshold_low": 25000,
      "threshold_low_param": null,
      "low_inclusive": true,
      "threshold_high": null,
      "threshold_high_param": "THRESHOLD_GOODS_SERVICES",
      "high_inclusive": false,
      "required_action": "send invitations to quote via the Procurement Portal to at least three appropriate sources, including at least one SME or VCSE organisation and one local supplier (where appropriate and possible)",
      "approver": null,
      "evidence_source": ["procurement_portal", "spend_data"],
      "verbatim_quote": "Goods and Services: £25,000 or more and less than the Threshold … Invitations to quote must be sent via the Procurement Portal to at least three appropriate sources,"
    }
  ],
  "excluded": [
    { "clause": ["2.1", "2.2", "2.3"], "reason": "purpose statements; no testable obligation" }
  ],
  "notes": [
    {
      "clauses": ["6.15", "App B row A"],
      "page": [5, 12],
      "issue": "6.15 counts VAT in Total Contract Value, but App B thresholds are 'exclusive of VAT'",
      "verbatim_quote": "Value Added Tax … Total Value exclusive of VAT"
    }
  ]
}
```

Field rules:
- `rule_id`: `CPR-01`, `CPR-02`, … sequential in document order (body
  clauses first, then App A, B, C).
- `clause`: as printed (`"7.4.1"`) or an appendix item name from Step 2.
- `page` (1-based): an integer when every excerpt of the quote is on one
  page, or a list with **one page per excerpt** when the quote spans a page
  break.
- `scope`: list from `goods_services`, `works`, `concessions`,
  `light_touch`, or `["all"]` on its own when the clause doesn't limit the
  category.
- `condition`: plain-English trigger, including "exclusive of VAT" for
  Appendix B figures.
- `required_action` / `approver`: role as printed ("S.151 Officer",
  "Monitoring Officer", "relevant Service Director"; keep the PDF's own
  spelling variants such as "S151" vs "S.151"), or `null`.
- `evidence_source`: where an auditor would find evidence, one or more of:
  `spend_data` (payments over £500 in data/spend), `contracts_finder`
  (published notices in data/contracts.csv), `procurement_portal` (quote and
  tender invitations, submissions, opening records), `approval_record`
  (approvals, waivers, exception and board reports, Key Decision records),
  `contract_file` (contract documents, clauses, bonds, insurance, risk
  assessments), `register` (contract register, seal register, signed-documents
  register), `case_record` (individual social care case notes).
- `verbatim_quote`: copied exactly. Line breaks become single spaces; nothing
  else changes: keep curly quotes, dashes, spelling, capitalisation and the
  PDF's own errors. Never include the bullet glyph or the page footer.
  Join separate excerpts (row label and cell, bullet items, text across a
  page break) with ` … ` (space, U+2026 horizontal ellipsis, space). Each
  excerpt must be at least 12 characters and must appear on its page in the
  plain or the layout text.

`notes`: contradictions and drafting gaps, each with `clauses` (list),
`issue` (one or two sentences, neutral wording) and optionally `page` +
`verbatim_quote` (verified the same way). These were seen when this skill was
written. Confirm each against the text, record the ones that hold, and add
any others you find:
- 6.15 counts VAT in Total Contract Value; App B values are "exclusive of VAT".
- Exactly £500,000 falls in no band: App A row 2 "less than £500,000" vs
  row 3 "Above £500,000"; App B row B2 "less than £500,000" vs row C "Above
  £500,000". Exactly £2.5m: App A row 4 heading "£2.5million or more" vs its
  text "in excess of £2.5million". App C row E: "below" vs "greater than" the
  Threshold.
- 4.3 makes any award "over £500,000" a Key Decision; App A row 4 requires
  Executive approval instead.
- 7.3 says only the Monitoring Officer and/or S.151 Officer may grant a
  waiver; 7.2.2 gives discretion to the Executive Director/Chief Executive.
- 1.4 names four contract categories; App B note `***` says there are three
  thresholds.
- 6.5 says thresholds are published on the intranet, yet App B states them.
- Placeholders: "Part []", "Parts [] (Call-In) and [] (Forward Plan)".
- Numbering: 5.2 reads as a third item of the 5.1 list (5.2.1 likewise);
  6.23 is a heading numbered as a clause.
- Garbled text: App C row C ("…no further competition is being undertaken a
  competition has already been undertaken…"), App C row E (a variation
  requires an "extension report"), 7.4.2 ("provided and an exception
  report"), App A row 4 ("Service Director / to award").
- 9.2 "kept for three years" (no start point) vs 9.3 "three years from the
  award of the contract".

## Step 5: verify, fix, repeat

```
.venv/bin/python .claude/skills/extract-rules/verify_quotes.py
```

It checks the schema and enums, sequential rule IDs, that parameters are
declared, used and null, that every quote excerpt is on its stated page, and
that every PDF clause and appendix item is in `rules` or `excluded`. Fix every
failure against the PDF text, never by loosening the check or editing the
verifier, and rerun until it prints `ALL CHECKS PASSED`. If a quote cannot be
made to match, move that clause to `excluded` with reason "quote not
verifiable".

## Step 6: report to the auditor (under 250 words)

Rules by `type`; the anti-avoidance rule id(s); the threshold ladder (bounds,
parameters and rule ids); excluded entries by reason category (counts, not
the full list); the notes in one line each. End by asking the auditor to
supply the three `THRESHOLD_*` values with their source (or decide to run
the spend tests on the stated £1,000 / £25,000 / £500,000 / £2.5m bounds
only) before the spend-analyst runs.
