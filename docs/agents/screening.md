---
title: Screening
date: 2026-12-06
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

The local worker extracts every page of a text-layer PDF in order. It applies the existing model redaction
profile before any model receives text. Models sit behind the `Inference` port in
`core/screening/inference.py`. An adapter returns `Scored`, `Unusable` or `Unavailable`. The
composition root injects the deterministic mock from `adapters/inference/screening/`.

`screen` in `core/screening/worker.py` holds every adapter to the same rules. `verify` checks that
each Evidence quote appears on its cited page of the model-safe pages after NFC normalization and
whitespace collapsing. It also checks that each cited criterion is in the policy and the score lies
from 0 to 1. Any failed check makes the whole result unusable. The core, not the adapter, assigns
the Band. An unusable result goes to manual triage with a `model_` reason, such as
`model_evidence_not_on_page`. An unavailable result goes to manual triage as `model_unavailable`.
Neither is retried or turned into a low score. An adapter that raises instead leaves the lease to
expire and retry. See [the intake guide](intake.md) and
[the Inference port resolution](https://github.com/phuc1nguyen/talentflow-prototype/issues/3#issuecomment-7759996939).

A Recruiter reviews the saved Evaluation at `/screening/jobs/{job_id}`. A Disposition appends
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
