# Deterministic Evaluation mock

The local, in-process mock evaluates model-safe pages for Stage 04. It has no model service,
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
# Other scopes: silico-other, carbon-bank-tier2 and carbon-bank.
```

The worker calls the same `run_once` used by tests. A claim leases one job for 60 seconds.
An expired lease can be retried up to three attempts total. An exhausted job goes to manual
triage. The text-layer PDF path routes unreadable, encrypted, blank or redaction-refused
input to manual triage with no Evaluation. On valid input it calls the in-process mock and persists
one advisory Evaluation, fenced by the active lease. Job status exposes the state without
returning CV content, the original filename, or Evaluation evidence.

## Four-page CV and human review replay

Open `/sign-in` on the demo listener. Local one-time actor codes are in
`.keys/course-credentials.json`. Sign in as `SI_RECRUITER` and upload the
[high-fit PDF](../../../tests/screening/fixtures/fixture-s04-si-high-cv.pdf) to the Silico case
systems specialist Requisition. Set family name to **Đắc**, middle name to **Vân**, given name to
**Lam**, tier to **1**, and consent to **2026-12-01T09:00:00Z**. Open the status page and confirm
it is queued. Run the worker for `silico-reference`, then follow **Open screening review**.

| PDF content | Advisory result | Matched PDF pages | Missing qualifications |
| --- | --- | --- | --- |
| [High](../../../tests/screening/fixtures/fixture-s04-si-high-cv.pdf) | 0.85, Shortlist | SQL on 1, queue on 2, audit on 3 | Continuity |
| [Later-page change](../../../tests/screening/fixtures/fixture-s04-si-changed-cv.pdf) | 0.60, Review | SQL on 1, queue on 4 | Audit, continuity |
| [Mid](../../../tests/screening/fixtures/fixture-s04-si-mid-cv.pdf) | 0.60, Review | SQL on 1, queue on 2 | Audit, continuity |
| [Low](../../../tests/screening/fixtures/fixture-s04-si-low-cv.pdf) | 0.25, Triage | SQL on 1 | Queue, audit, continuity |

The workbench labels the excerpts as model-safe text. The high-fit CV cites
“Đối soát nhật ký / audit trail reconciliation” on PDF page 3 at `[9, 54)` in that text.
The changed CV removes that evidence and moves “Hàng đợi bất đồng bộ / async job queue” from page 2 at `[78, 116)` to page 4 at `[74, 112)`.
The replay tests submit the two sets of bytes to equivalent fresh databases with the same
actor, Requisition, policy, original filename, name, tier and consent. Both decisive spans lie
beyond character 4,096 of the joined redacted text. Scoring only that prefix gives 0.60 for
the original CV and 0.25 for the changed CV.

Choose **Shortlist**, enter a rationale and save the Disposition. The page shows the source
Shortlist and revision plus the Recruiter and time. Enter an approval rationale and select
**Approve revision 1**. A later Disposition creates a new revision that requires its own
approval. The low-fit CV remains available for human review after completion. The worker
records only the advisory result. This prototype has no rejection notification path.

Replay the high-fit CV as `CB_T3` in the Carbon Bank reconciliation analyst Requisition
with tier **3** and `just worker --scope carbon-bank --once`. A Carbon Bank Recruiter with
clearance 2 can process a separate tier-2 upload through the same Requisition and the
`carbon-bank-tier2` poll. Review and approval are scoped to the Recruiter's tenant, Client Pod
where required, and clearance. The same workbench puts unreadable and
[redaction-refused](../../../tests/screening/fixtures/fixture-s04-model-refused-cv.pdf)
CVs in manual triage without an Evaluation.

Run the [PDF replay](../../../tests/screening/test_pdf_replay.py) and
[review tests](../../../tests/screening/test_review.py) with Docker running.

```sh
uv run --locked pytest tests/screening/test_pdf_replay.py tests/screening/test_review.py
```

This demonstration uses single-Candidate Shortlists, text-layer PDFs and literal matching
against four fictional Requisition criteria. Approval is recorded in Screening. Delivery
through the guest redaction and publication workflow is a separate integration. Model quality,
OCR, hiring outcomes and batch capacity above 25 CVs remain unmeasured.

[Glossary](../../../GLOSSARY.md#screening) · [Redaction guide](../../agents/redaction.md) ·
[Postgres queue ADR](../../adr/0002-postgres-job-queue.md).
