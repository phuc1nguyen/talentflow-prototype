# Deterministic Evaluation mock

BP05 supplies a local, in-process mock for synthetic Stage 04 input. It has no model service,
API key, network call, or database requirement. It returns an advisory Evaluation for human
review. A valid low-fit CV can receive a `triage` band.

## Run locally

From the repository root with the locked dependencies available, supply a single JSON document
on standard input. This example uses invented model-safe page text and criteria.

```sh
uv run --locked python -m talentflow.adapters.cli.screening.evaluation_mock <<'JSON'
{
  "pages": ["Synthetic CV overview", "SQL joins for case reconciliation"],
  "policy": {
    "ref": "example-v1",
    "criteria": [
      {"key": "sql", "points": 75, "span": "SQL joins for case reconciliation"},
      {"key": "queue", "points": 25, "span": "Async job queue"}
    ]
  }
}
JSON
```

Expected standard output (exit `0`):

```json
{
  "policy_version": "example-v1",
  "score": 0.75,
  "band": "shortlist",
  "matched": [
    {"criterion": "sql", "page": 2, "start": 0, "end": 33, "excerpt": "SQL joins for case reconciliation"}
  ],
  "missing": ["queue"]
}
```

## Input and result

- `pages` preserves original PDF page order, including empty pages. Supply only the one-way
  redacted text allowed by `Profile.model`. The worker owns the authorized CV read, text
  extraction, and Redaction. The standalone mock trusts the caller to supply synthetic,
  model-safe text. It receives no filename, Candidate identifier, or scope.
- `policy.ref` identifies an immutable Requisition policy version. Each entry in
  `policy.criteria` supplies a unique nonblank `key`, a nonnegative integer `points`, and a
  nonblank literal `span`. Total points must be positive.
- The mock normalizes pages and spans to NFC. Matching is literal and case-sensitive. Each
  criterion contributes at most once, at its earliest page and first offset on that page.
  The score is matched points divided by total points. The assumed thresholds are
  `shortlist` at 0.75 and above, `review` at 0.45 and above through values below 0.75,
  and `triage` below 0.45.
- `matched` and `missing` follow policy order. A citation identifies the original
  one-based PDF page and its zero-based, end-exclusive Unicode code point range within the
  NFC model-safe page. The indexed substring is the returned `excerpt`. Blank pages stay in
  the count. No coordinates point into original unredacted text.
- The callable is `evaluate(pages, policy)` in `talentflow.core.screening.inference`. A
  malformed or empty input raises `InvalidEvaluationInput` and produces no Evaluation. At the
  command line, invalid JSON, malformed fields or policy, and wholly blank pages yield exit
  `2`, an error and next action on standard error, and no result on standard output. Unreadable
  PDFs and Redaction refusals require manual triage before this mock is called.

## Local worker

Start from a fresh synthetic profile. The multipart form at `/intake/` requires a signed local
Recruiter session, structured CandidateName, Confidentiality Tier, and the recorded consent time.
Keep the worker stopped while checking the returned `202`, its relative status URL, and the
`queued` state before processing.

```sh
just db-up screening-demo
source .keys/demo-screening-demo.env
just migrate
just seed-demo
PORT=8095 just demo
```

In a second shell, activate the same database profile. Select a precise synthetic poll scope.
Use `--once` to poll each selected scope once, or omit it to keep polling.

```sh
source .keys/demo-screening-demo.env
just worker --scope silico-reference --once
# Other supported scopes: silico-other and carbon-bank.
```

The worker calls the same `run_once` used by tests. A claim leases one job for 60 seconds.
An expired lease can be retried up to three attempts total. An exhausted job goes to manual
triage. The starter text-layer path routes unreadable, encrypted, blank or redaction-refused
input to triage with no Evaluation. On valid input it calls the in-process mock and persists
one advisory Evaluation, fenced by the active lease. Job status exposes the state without
returning CV content, the original filename, or Evaluation evidence.

BP06 covers the full PDF processing and human review replay, including changes to actual
later-page content. The contract demonstrates deterministic behavior on synthetic fixtures.
Provider quality, production throughput, and hiring outcomes remain unmeasured.

[[../../../GLOSSARY#Screening Job|Glossary]] · [[../../agents/redaction|Redaction guide]] ·
[[../../adr/0002-postgres-job-queue|Postgres queue ADR]].
