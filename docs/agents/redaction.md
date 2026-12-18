---
title: Redaction
date: 2026-12-05
tags: [agents, redaction, lib]
status: active
---

# Redaction

`lib/redaction` removes personal data from a CV's extracted text before the text leaves the core.
It is a library: it imports nothing from `talentflow.core` or the adapters, so the types it needs,
such as `CandidateName`, live in it. Screening and sharing call the same function with different
profiles. Issue #13 settles what it catches and how it marks a value.

## The call

```python
redact(pages, name=CandidateName(...), profile=Profile.model) -> Redacted | Refused
```

- `pages` is the CV's extracted text, one string per page. Pages come back NFC-normalized.
- `name` is the candidate's name as intake records it: family, middle and given parts, each with
  its accent-free form.
- `Profile.model` runs before the AI model. `Profile.guest` produces the anonymized CV for
  reviewers and also removes employer names from the work-history section.

Keep this signature stable. A better detector changes `engine.py`, not the call.

## The result

- `Redacted` holds the pages and one `Finding` (type, page, marker) for each replaced value.
- `Refused` holds the residuals (type, page) found when every detector runs again on the output.
  It has no pages, so a caller cannot use a refused CV by mistake. Do not share a refused `guest`
  CV. Send a refused `model` input to manual triage, not to the AI model.

Match on the result type: `match result: case Redacted(): ... case Refused(): ...`.

## Rules

- Redaction is one-way. No result holds an original value, and no marker-to-original map exists
  anywhere. Do not add one. A recruiter who needs a real value opens the original CV in the core.
- A marker is `[PII_<TYPE>_NN]`, numbered within one CV. The same value gets the same marker on
  every page. Two different values of one type get different numbers.
- Health data goes whole. A health-check title (`Kết quả khám sức khỏe`, `Appendix: health
  check`) takes everything up to the next CV section heading or the end of the page as one
  `health` value, and a sentence that names a disability or chronic condition goes as one value.
  The page is redacted, not refused: a pre-employment health check is a routine attachment, and
  refusing it would send those candidates to manual triage (#93).
- Ethnicity is a labeled field (`Dân tộc:`, `Ethnicity:`), like religion and hometown.
- Tests use synthetic data only: invented names and numbers that are clearly fake. Do not copy
  text from the client brief into the repository.
