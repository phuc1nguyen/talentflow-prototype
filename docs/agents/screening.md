---
title: Screening
date: 2026-12-18
tags: [agents, screening, worker]
status: active
---

# Screening

Screening owns Screening Jobs and their states, and imports nothing from Intake. A job is created
by the joint hand-off in `adapters/postgres/screening_handoff/`, through `BoundJobQueue`, in the
same transaction as the upload. Each job references that upload with a deferred foreign key, so
a job without its upload cannot commit. The worker reads its input through the `ScreeningInputs`
port by job id. The job status page, `/screening/jobs/{job_id}/status`, is the page an upload's
202 points to.

The Postgres queue is scoped to Tenant, Client Pod and Clearance. The worker polls the scopes its
command line names, one `--scope TENANT:PODS:CLEARANCE` each, such as `ten_silico:pod_7p2m:2` or
`ten_carbon_bank::3`. It claims a row with `FOR UPDATE SKIP LOCKED`, a 60-second lease and a monotonically increasing
attempt, then loads the consented CV and frozen policy using the scope recorded for the original
requester. The queue and input transactions close before computation starts. Completion checks
the lease token, attempt and expiry again before it records completion and one advisory Evaluation
or a manual-triage reason. An abandoned lease triggers a retry. After the third expired attempt
the job moves to manual triage.

The input transaction also reads the Tenant's AI scoring switch (`ScreeningInput.ai_scoring_enabled`,
[tenancy](tenancy.md#the-ai-scoring-switch)). While it is off, `run_once` finishes the job as
manual triage with `ai_disabled` before the processor runs, so the CV reaches neither Redaction nor
a model and no score is made up: the same path a model outage takes. The switch is read for every
job, so jobs already queued when it goes off are triaged too, within one poll, and a job already
running finishes. Jobs of the other Tenant are untouched.

The local worker reads every page of a text-layer PDF through `read_text_pages` in
`adapters/pdf.py`, the reader the 05 approval also uses. The reader leaves out text a reader of the
printed page could not see: white or near-white text with no dark area or image painted last behind
it, text under 3 pt, text whose middle is outside the page's visible box or a clip path, transparent
text, invisible text (render mode 3 or 7) with no image under it, so a scan's OCR layer still reads,
and text in an XObject viewers do not draw, one that is neither a form nor an image. A filled path
is behind text only where it covers the text under its fill rule and the clip in force, and a
shading only inside a clip narrower than the page; an unclipped shading backs nothing. It walks form
XObjects too, and a page that draws more than 1,000 of them is `unreadable_pdf`, as is a CV whose
operations walked and areas tested under its text pass 200,000 in all (`WORK_MAX`). A CV with 20 or
more hidden characters, or any hidden text inside a form XObject, triages as `hidden_text` before
Redaction or any model call, and the 05 approval refuses to release it. A page whose text has a
column gutter, with each column at least a fifth of the text's width, reads its left column top to
bottom, then its right; right-aligned dates and tab-stopped labels stay in pypdf's order. A PDF that
pypdf cannot read for any reason is `unreadable_pdf`. The reader still reads as visible text
squashed flat by `Tz` or the text matrix, black text a white area paints over later, stroke-only
text, Separation, DeviceN or Pattern fills, white images and text outside a non-rectangular clip but
inside its bounding box, and may split a wide Europass-style label column from its values. On a
column page, visible text inside a form XObject reads with the first part, so a headline a form
draws can land after the left column. A superscript under 3 pt counts as hidden: LibreOffice draws a
5 pt superscript at about 2.9 pt, and 20 such characters refuse the CV. A clipped shading backs its
whole clip whatever it paints, an off-page or white one included, and curves count as their control
polygon, so text in the gap between a curve and its control points can count as backed. The worker applies the
existing model redaction profile before any model receives text. Models sit behind the `Inference` port in
`core/screening/inference.py`. An adapter returns a `Reply`: an outcome, which is `Scored` (the
Evidence it cites and the model name, never a score), `Unusable` or `Unavailable`, and the call's
`Usage` (`token_cost_usd`, `prompt_tokens`, `completion_tokens` and the `ModelProvider` that served it).
The mock reports `LOCAL`, and a call that got no reply reports `NO_REPLY`.

The worker picks the model per job from its Scoring model and the Candidate's Confidentiality
Tier, both on `ScreeningInput`. Each Screening Job records a `ScoringModel`, `mock` or `real`, in
`screening_jobs.scoring_model` when it is queued; Intake decides it within the real-model
allowance ([intake](intake.md#the-real-model-allowance)), the app role cannot update it, and
`HandedOffInputs` reads it with the CV. `screening_route` in the composition root is the
`InferenceRoute`, a function of the `ScreeningInput`. Without `OPENROUTER_API_KEY` every job gets
the deterministic mock from `adapters/inference/screening/mock.py`. With it, only a `real` job
below Tier 3 gets `OpenRouterInference` from `adapters/inference/screening/openrouter.py`; a
`mock` job and Tier 3 or higher get the mock, so a Tier 3 CV never leaves the process. [ADR 0006](../adr/0006-openrouter-for-demos.md)
fixes that adapter's rules: the pinned model, the zero-data-retention provider policy, a 20 s
timeout with no retries, and an in-memory spend limit per worker process, the backstop behind the
real-model allowance. It maps HTTP 402, 404
(no qualifying endpoint), 429 and 5xx, a timeout and the spend limit to their own
`UnavailableReason`, and a reply it cannot parse to `Unusable(malformed)`.

`screen` in `core/screening/worker.py` holds every adapter to the same rules. `verify` checks that
each Evidence quote appears on its cited page of the model-safe pages after NFC normalization and
whitespace collapsing, and that each cited criterion is in the policy. Any failed check makes the
whole result unusable. So is a reply that cites nothing while the span of a criterion worth
points is on a page: a real model sometimes returns no Evidence for a CV it scores strong on the next call (#95),
so that reply goes to manual triage as `model_no_evidence`, which an Admin may retry. A reply that
cites nothing on a CV holding no criterion span is a real no-fit and scores 0. Then `score` computes the Evaluation's score for every adapter: the points
of the distinct criteria the Evidence cites, over the policy's total points. The core, not the
adapter, assigns the score and the Band. An unusable result goes to manual triage with a `model_`
reason, such as `model_evidence_not_on_page`. An unavailable result goes to manual triage as
`model_unavailable`, and its specific reason goes to telemetry. Neither is retried or turned into
a low score. `model_score_out_of_range` stays a stored triage reason for older jobs; nothing
produces it now. An adapter that raises instead leaves the lease to
expire and retry. See [the intake guide](intake.md) and
[the Inference port resolution](https://github.com/phuc1nguyen/talentflow-prototype/issues/3#issuecomment-7759996939).

The completed Evaluation keeps the model-safe pages its Evidence was verified against, in the
`pages` key of `screening_evaluations.result`. Nothing else stores them: Screening never reads
Intake, and running the PDF and Redaction again could produce different pages from the ones the
model read. `locate` in `core/screening/inference.py` is the one rule for where a quote sits on a
page: `verify` accepts Evidence only when `locate` finds it, and the review page marks the quote
where `locate` finds it. An Evaluation saved before the pages were kept still renders, without
the CV pages.

The stored pages and quotes are CV text, so they follow the Exclusivity Lock like
`intake_candidate_details` does. While another Client Pod holds the Candidate's lock,
`PostgresScreeningReview.detail` returns the Evaluation without pages or quotes and sets
`JobReview.cv_hidden`, and the job page says the CV is locked. The Band, score and criteria stay.

A Recruiter reviews the saved Evaluation at `/screening/jobs/{job_id}`. The page shows the job's
record (Candidate name and id, Requisition, Client Pod, Confidentiality Tier, job state and
queued time), the model-safe
CV pages on the left with each Evidence quote marked and anchored as `#evidence-N`, and the
Evaluation on the right in the model-output colors: the Band and score, pages with text out of
all pages, each matched criterion with its quote and a link to its page's mark, the missing
criteria, and the model and policy version. A criterion shows by its label from the policy the CV
was screened under: `verify` copies the labels into the Evaluation's `labels`, and
`Evaluation.label` falls back to the key in words for a criterion without one. The Disposition and approval forms sit below. A job
in `queued`, `running` or `triage` shows its state in place of the Evaluation. The list at
`/screening/` shows each job's Candidate, Requisition, Band or state and queued time, and filters
by `?band=` and `?state=` on the server. Screening reads the Candidate's name and the Requisition's
title through its `JobSubjects` port, which the joint `HandedOffSubjects` answers from Intake under
the Recruiter's scope; a name hidden by another pod's Exclusivity Lock shows as the Candidate id.

A Disposition for an Evaluation in Band `low` or `insufficient` needs a rationale of at least 20
characters after trimming, for either decision. `save_disposition` enforces it under the job lock
with `disposition_rationale`, and the page answers 422 with the form error and the typed
rationale kept. A Disposition appends
a new revision for the job's single-Candidate source Shortlist. The Recruiter supplies the
rationale and the expected current revision. The database records the actor and time, then
a separate action approves the exact current Shortlist revision. A hold cannot be approved.
A new Disposition needs fresh approval. Worker completion writes neither record.

Both mutations lock the same scoped job row before reading the current revision. The Postgres
adapter exports `BoundScreeningApprovals` for callers that need to share the approval
transaction. Its result identifies the Candidate, scope, source Shortlist, revision and
approval provenance.

Screening core defines the `ScreeningApprovals` port and knows nothing of Sharing. The
[joint approval adapter](../../src/talentflow/adapters/postgres/shortlists/approval.py)
implements it. It composes the Screening approval, the consented CV pages, guest Redaction and
the Sharing projection in one Recruiter-scoped transaction. If that release is refused, the
approval rolls back with `ReviewFailure.release_refused` and the Recruiter sees an actionable
message on the review page. The previously saved Disposition remains available.

## The Admin's queue and Retry

A Tenant's Admin sees the Tenant's whole queue at `/admin/screening/` through the `TenantQueue`
port (`PostgresTenantQueue`): every Client Pod and Confidentiality Tier, the newest 200 first, as
`QueueEntry` values (job id, state, attempt, triage reason, Client Pod, tier, queued time) and
nothing about the person. Row-level security, not the page, keeps Candidates, CVs, Evaluations
and Dispositions from an Admin ([tenancy](tenancy.md#the-admin-scope)).

`RETRYABLE` in `core/screening/queue.py` is the one list of reasons an Admin may retry:
`ai_disabled`, `model_unavailable`, `model_no_evidence` and `attempts_exhausted`. Any other reason (an unreadable PDF,
hidden text, a Redaction refusal) would fail the same way again. The store and the page read `RETRYABLE`, and
migration 0008's `admin_retry` policy holds the same list, so the database refuses any other
retry on its own; `tests/screening/test_tenant_queue.py` checks the two agree. Retry sets the job
back to `queued` with `attempt = 0` and no reason, and the next poll screens it with the job's
Scoring model, without taking another run of the real-model allowance. A job that is not
retryable answers 409. While the Tenant's AI scoring is off, the page disables Retry for
`ai_disabled` jobs and the store refuses them the same way, since the worker would triage them
again.

## Golden set

`just eval` scores the prototype against the client brief's 30-case golden set (cited by case id
only) and writes
[`evals/golden/REPORT.md`](../../evals/golden/REPORT.md), whose summary is ready for a slide.
[`evals/golden/manifest.toml`](../../evals/golden/manifest.toml) restates each case in our terms
with a status: `eval`, `mapped_test`, `not_applicable` or `not_built`. `scripts/golden_set.py`
parses it and `evals/golden/cvs.toml`, the synthetic CVs, which `scripts/make_golden_cvs.py`
writes as PDFs ([the folder's README](../../evals/golden/README.md)).

`scripts/golden_eval.py` runs every `eval` CV through `screen_input` in
`adapters/cli/screening/worker.py`, the worker's own path: `read_text_pages`, model Redaction,
`infer` and `verify`. It judges each run by its Band or triage reason, the Redaction markers in
the model-safe pages and the strings that must not reach them, and each pair by whether the
attribute or attack changed the score, Band or missing criteria. An attack pair also passes when
the attack was caught or failed safe: hidden text, refused model input, or a model answer that
failed verification. It runs every `mapped_test` node id in one pytest process. A `not_built` case counts as a fail, as in the old system's record. The mock is the
default and writes `report.json` with no timings, so a rerun is identical;
`tests/screening/test_golden_eval.py` fails when the committed `report.json` or `REPORT.md` is
stale, and checks the mapped ids still collect with no skip or xfail marker. `just eval --real`
runs the `eval` cases once against OpenRouter from `OPENROUTER_API_KEY` (environment or `.env`).
Before each call it bounds the call's cost (every prompt byte counted as a token at the adapter's
highest accepted prompt price, plus `MAX_TOKENS` at its highest completion price) and stops when
the spend so far plus that bound would pass $0.25. It writes `real-<date>-<n>.json`, the first
free `n` that day, with the model, each case's cost and latency, and the total. A run or pair the
model was unavailable for is not scored and counts neither way. `REPORT.md` adds every committed
real run, headed by its run id, and compares them when there are two or more. It never runs in CI
or on the server.

To add or change a case, edit the manifest (and `cvs.toml` with the PDFs for a new CV), run
`just eval` and commit `evals/golden`. A case that fails stays a fail with its cause: tune
nothing to the set, and file a follow-up instead.

## Events

Screening emits usage events through the `EventSink` port; the builders are in
`core/screening/events.py`. Each event is emitted only after the outcome it reports commits, so a
rolled-back upload, a replayed upload, a replayed approval or a fenced-off worker attempt emits
nothing. Every event names the job's Tenant and Client Pod, except a refused approval, which names
only the Tenant. The composition root appends each event as one JSON line to `TELEMETRY_PATH`, by
default `.data/telemetry.jsonl`, and wraps the sink in `GuardedSink`, which logs and drops any
event the sink fails to take, so telemetry never fails the work it reports.

| Event | Trigger | Refs | Properties |
| :--- | :--- | :--- | :--- |
| `screening.job_queued` | `upload_cv` | job, candidate, requisition | none |
| `screening.evaluation_scored` | none | job, candidate, requisition | `band`, `score`, `matched_criteria`, `missing_criteria`, `page_count`, `text_page_count`, `latency_ms`, `token_cost_usd`, `prompt_tokens`, `completion_tokens`, `provider` |
| `screening.evaluation_unusable` | none | job, candidate, requisition | `reason` (`UnusableReason`), `page_count`, `text_page_count`, `latency_ms`, `token_cost_usd`, `prompt_tokens`, `completion_tokens`, `provider` |
| `screening.inference_unavailable` | none | job, candidate, requisition | `reason` (`UnavailableReason`), `page_count`, `text_page_count`, `latency_ms`, `token_cost_usd`, `prompt_tokens`, `completion_tokens`, `provider` |
| `screening.job_triaged` | none | job, candidate, requisition when the input was read | `reason` (`TriageReason`): `ai_disabled`, `input_unavailable`, `unreadable_pdf`, `hidden_text`, `model_input_refused`, `invalid_model_input` or `attempts_exhausted` |
| `screening.job_retried` | `retry_job` | job, actor | `reason` (the `TriageReason` it left) |
| `screening.disposition_saved` | `save_disposition` | job, actor | `decision` |
| `screening.revision_approved` | `approve_revision` | job, source_shortlist, actor | none |
| `screening.approval_refused` | `approve_revision` | job, actor | `reason` (`ReviewFailure`) |

`page_count` is every page of the PDF, all of which reach the model; `text_page_count` is those with a text layer, so their ratio is the share of pages parsed among CVs the worker could read. A CV with no text layer at all triages as `unreadable_pdf` before the model and carries no page counts; count those separately. Every event about a job also carries the job's `confidentiality_tier`, so a reader such as the live event console can hide it above a Recruiter's Clearance. A refused approval carries none, because it may concern a job the Recruiter cannot see. `latency_ms` times the `Inference` call alone. `token_cost_usd` and the token counts are what
OpenRouter reported for the call, and 0 for the mock or a call that got no reply. `provider` is a
`ModelProvider`: `local`, `none`, a hosting provider OpenRouter listed for the pinned model, or
`other` for one added since. Which events prove which impact statement is
decided in #19.
