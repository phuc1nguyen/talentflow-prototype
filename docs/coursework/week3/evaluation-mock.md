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
The upload returns `202` with a relative status URL and a `queued` job.

```sh
just db-up screening-demo
source .keys/demo-screening-demo.env
just migrate
just seed-demo
PORT=8095 just demo
```

`just demo` runs the app listener and a worker that polls every synthetic scope:
`silico-reference`, `silico-other`, `carbon-bank-tier2` and `carbon-bank`. Both use the sourced
profile, and Ctrl-C stops both. The job status page polls every 2 seconds until the job is
**Completed** or in **Manual triage**, then stops polling.

`just worker` still polls selected scopes on its own. Use `--once` to poll each selected scope
once, or omit it to keep polling.

```sh
source .keys/demo-screening-demo.env
just worker --scope silico-reference --once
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
it is queued. Wait for **Completed**, then follow **Open screening review**.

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
with tier **3**, which the `carbon-bank` poll processes. A Carbon Bank Recruiter with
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

## Live Screening to Guest Review

Start the local worker replay with a new profile name, such as `screening-sharing-demo`.
Run `just migrate` and `just seed-demo` on that profile. Before uploading, open `/sharing/`
as the signed-in Silico Recruiter and verify that no approved Shortlists or saved
publications are present.

```sh
just db-up screening-sharing-demo
source .keys/demo-screening-sharing-demo.env
just migrate
just seed-demo
PORT=8095 just demo
```

1. Upload the [live Shortlist CV](../../../tests/screening/fixtures/fixture-s05-live-approved-cv.pdf)
   with the Silico Requisition, CandidateName, tier and consent described above. Wait for
   the job status to reach **Completed**.
2. Open the Screening review, save a **Shortlist** Disposition and approve its exact
   revision. Approval runs native guest Redaction on the consented source PDF. Screening
   approval and the guest-safe projection commit together.
3. In `/sharing/`, find the same source Shortlist and revision in **Approved Shortlists**,
   preview the packet and select **Publish Shortlist**. Open the one-time Guest Review
   Link in an independent browser profile without signing in as a Recruiter. Confirm the
   invitation. The browser continues to `/guest/sharing/view`. Reload it and verify page 3
   contains the audit evidence and page 4 contains “Live handoff rehearsal alpha.” To
   check restart persistence, stop the app and repeat `PORT=8095 just demo` with the same
   profile and demo keys, then reload in the same guest profile.
4. Separately upload the [guest refusal CV](../../../tests/screening/fixtures/fixture-s05-live-held-cv.pdf)
   using the same form settings. Process it and confirm it reaches a 0.85 advisory
   Evaluation. Save a **Shortlist** Disposition and try to approve its revision.
   Guest Redaction reports a hold in Screening with guidance to correct the source.
   The saved Disposition remains visible. The refused revision stays unavailable in the
   Sharing picker and yields no guest packet.

The [joint handoff tests](../../../tests/test_shortlist_handoff.py) also exercise the exact
revision, out-of-scope access and atomic rollback under the application database login.

```sh
uv run --locked pytest tests/test_shortlist_handoff.py
```

This demonstration uses single-Candidate Shortlists, text-layer PDFs and literal matching
against four fictional Requisition criteria. The live guest replay covers Silico. The
[Sharing guide](../../agents/sharing.md) describes the separate seeded Carbon Bank control.
Model quality, OCR, hiring outcomes and batch capacity above 25 CVs remain unmeasured.

[Glossary](../../../GLOSSARY.md#screening) · [Redaction guide](../../agents/redaction.md) ·
[Postgres queue ADR](../../adr/0002-postgres-job-queue.md).
