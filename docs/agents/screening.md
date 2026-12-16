---
title: Screening
date: 2026-12-06
tags: [agents, screening, worker]
status: active
---

# Screening

The Postgres queue is scoped to Tenant, Client Pod and Clearance. The worker polls explicitly
selected synthetic scopes. It claims a row with a 60-second lease and a monotonically increasing
attempt, then loads the consented CV and frozen policy using the scope recorded for the original
requester. The queue and input transactions close before computation starts. Completion checks
the lease token, attempt and expiry again before it records completion and one advisory Evaluation
or a manual-triage reason. An abandoned lease triggers a retry. After the third expired attempt
the job moves to manual triage.

`just demo` runs the course listener and a worker that polls every synthetic scope as one
process tree ([the demo launcher](../../scripts/demo_launcher.py)). Stopping it stops both.
`just worker` polls selected scopes on its own.

The local worker extracts every page of a text-layer PDF in order. It applies the existing model redaction
profile before the deterministic mock receives text. The standalone mock documents its safe input
format, advisory bands and exact page citations. See [the intake guide](intake.md) and
[the Evaluation mock](../coursework/week3/evaluation-mock.md).

A Recruiter reviews the saved Evaluation at `/screening/jobs/{job_id}`. A Disposition appends
a new revision for the job's single-Candidate source Shortlist. The Recruiter supplies the
rationale and the expected current revision. The database records the actor and time, then
a separate action approves the exact current Shortlist revision. A hold cannot be approved.
A new Disposition needs fresh approval. Worker completion writes neither record.

Both mutations lock the same scoped job row before reading the current revision. The Postgres
adapter exports `BoundScreeningApprovals` for callers that need to share the approval
transaction. Its result identifies the Candidate, scope, source Shortlist, revision and
approval provenance. The course app uses the [joint approval adapter](../../src/talentflow/adapters/postgres/shortlists/approval.py)
to commit that approval and its Guest Review projection together. If the consented source
cannot be prepared, the approval attempt rolls back and the Recruiter sees an actionable
message on the review page. The previously saved Disposition remains available.
