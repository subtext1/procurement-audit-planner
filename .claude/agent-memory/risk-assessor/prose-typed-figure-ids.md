---
name: prose-typed-figure-ids
description: Bare risk ids or rule ids (e.g. "R-03", "CPR-80") in prose trigger the builder's typed-figure warning; refer to them in words or via [rule:...] tags
metadata:
  type: feedback
---

Don't write bare ids with two-digit numbers (risk ids like R-0x, rule ids outside a `[rule:...]` tag, tier keys) in statement, justification, evidence or focus text. The builder's TYPED regex flags any standalone 2+ digit number, e.g. "03" in "R-03".

**Why:** the first draft got 4 typed-figure warnings purely from cross-references such as "rated under R-03".

**How to apply:** refer to another risk by its theme in words ("rated under the split-purchase risk"); cite rules only inside `[rule:CPR-xx]` tags, which the builder strips before the check.
