---
title: Intake
date: 2026-12-18
tags: [agents, intake, postgres]
status: active
---

# Intake

Intake owns the Requisition, the CV bytes and filename, and the consented upload. A signed-in
Recruiter, whose token's `sub` becomes the uploading actor, sends a CV one of two ways. The
Intake page lists the Sample CVs and posts one to `/intake/samples`. Scripts and tests post one
PDF in a multipart request to `/intake/requisitions/{id}/uploads`, which the page no longer shows. A cookie-authenticated upload must come from the app's own origin. Consent is an explicit timestamp with an offset.
Structured names are normalized and have accent-free variants for redaction. Intake keeps
the original file bytes upstream and only queues after validating the request.

A Candidate is held once per Tenant, found by the sha256 of its CV. The same PDF uploaded twice in
one Tenant, from any Client Pod, is one Candidate with two uploads and two Screening Jobs. The
Candidate is two tables, as [the tenancy guide](tenancy.md#locked-candidates) describes:
`intake_candidates` (id, Confidentiality Tier from 1 to 3, CV sha256) and
`intake_candidate_details` (the CV bytes and the name in parts with accent-free forms). The
`intake_candidate_directory` view lists every Candidate within Clearance with `locked_at` and
`locked`; while another pod holds a lock, both tables hide the Candidate and only the directory
lists it (#49). It has no skills or seniority yet, because nothing extracts them from a CV.

One scoped transaction selects the Requisition and checks the operation receipt. It then finds
or creates the Candidate, asks the `ScreeningHandoff` port in `core/intake/ports.py` for a
Screening Job, and records the upload with that job id. The upload row is the receipt: it holds
the operation key, the fingerprint, the consent, the filename and the frozen Requisition policy.
The operation key is unique to a Tenant and verified actor. Its fingerprint covers the
Requisition, policy version, CV sha256, filename, normalized name, tier, a request for the real
model and consent instant,
except a consent instant the server stamped (`CvUpload.consent_stamped`, set for a Sample CV):
a retry carries a fresh stamp, so the receipt matches on the rest and keeps the first instant. An
exact retry returns the existing job. An authorized change returns a conflict, and a retry whose
prior receipt is outside current scope fails closed. A CV already held with another tier or
name is a conflict. A CV held above the Recruiter's Clearance, or locked by another pod, is
unavailable. A refused or lost attempt rolls back to a savepoint, so it leaves no Candidate, job
or upload.

Intake imports nothing from Screening; an import contract fails `just lint` otherwise.
`adapters/postgres/screening_handoff/` implements the hand-off on the upload's connection, and
answers Screening's ports from Intake's `Candidates` port. `consented_cv` reads the consented CV
and frozen policy for a job under the requester's scope. `handed_off` reads, under the Recruiter's
scope, the Candidate's display name (family, middle and given name parts) and the Requisition's
title for the jobs the Screening pages list. RLS decides both: a job whose upload is outside the
scope is absent, and another Client Pod's Exclusivity Lock leaves the name out.

A Requisition criterion is a `key`, `points`, a literal `span` and an optional `label`, the human
name the Screening pages show. The criteria are frozen into the upload with the policy. The filename and the optional tier-3
fixture clearance marker stay in Intake. See [the screening guide](screening.md).

## Sample CVs

`adapters/http/intake/samples.py` is the catalog of Sample CVs: for each PDF in
`adapters/http/intake/sample_cvs/`, a neutral label, what it demonstrates, its page count, the
Requisition it fits, the outcome the deterministic mock gives (a Band, or manual triage) and the
name parts the PDF prints. The catalog is the allowlist: `/intake/samples/{filename}` serves only
a listed file name, and `/intake/samples` screens only a listed one. No path from the request
reaches the file system.

When `OPENROUTER_API_KEY` is set, the composition root passes a `RealModelAllowance` to
`configure_intake`, and the page offers the real model ([the real-model
allowance](#the-real-model-allowance)). The page then heads the column "Expected with the mock"
and says that the real model scores Tiers 1 and 2 when asked, so its Band can differ, and that
Tier 3 stays on the in-process mock ([ADR 0006](../adr/0006-openrouter-for-demos.md)).

Screening a sample builds the same `CvUpload` an upload does and calls the same
`IntakeStore.submit`, so the Candidate by CV hash, the operation receipt and the hand-off to
Screening do not change. Only the bytes come from the catalog. The form posts the Requisition,
the Confidentiality Tier, the consent checkbox and the operation key rendered with the page;
consent is recorded as the server time when Screen is first pressed; pressing it again with the
same form replays the first job. The catalog's name parts are what
Redaction removes, so they must match the name the PDF prints. Screening the same sample again
with another Confidentiality Tier is a conflict, as for an upload, and the page says so.

Every sample fits the `bp02-criteria-v1` Requisitions `just seed-demo` inserts for both Tenants
(`scripts/seed_demo.sql`); `tests/test_sample_cvs.py` screens each one with the installed worker
in both Tenants and checks the outcome its row promises, and for a triaged sample its reason (`model_input_refused` for Sample E, `hidden_text` for Sample F). Per-Tenant sample sets wait for #9.

## The real-model allowance

The Intake page's "Score with the real model" checkbox, off by default, is the only way a CV
reaches the real model. The upload route takes no such field, so an uploaded file is always scored
by the mock. Without `OPENROUTER_API_KEY` the page shows no checkbox and refuses the field.

Ticking it passes a `RealModelRequest` to `IntakeStore.submit`: the visitor, the cap per visitor
and the total cap. The visitor is HMAC-SHA256 of the UTC day and `request.client.host` (after
uvicorn's proxy-header handling) under `VISITOR_HASH_KEY`, or a random per-process key when that
is unset, so a restart counts every visitor afresh. No address is stored, and one day's hash
links to no other day's. The caps are `REAL_MODEL_DAILY_PER_VISITOR` (default 5) and
`REAL_MODEL_DAILY_TOTAL` (default 100) per UTC day.

`submit` decides the model inside the upload's savepoint, after the operation receipt check. A CV
below Confidentiality Tier 3 calls `app.take_real_model_run(visitor, per_visitor, total)`, which
counts one run and returns true while both caps allow it. Tier 3 takes no run. The result is a
`ModelChoice`, `real` or `mock`, which goes on the `ScreeningRequest` and on the upload row
(`intake_cv_uploads.scoring_model`); the joint hand-off maps it to the job's Scoring model. So an
exact retry replays the first job and its model and takes no run, a retry with the checkbox
changed is a conflict, and a refused Candidate rolls the run back with the rest. A request with
no run left is not an error: the mock scores the CV and the accepted page says that no
real-model runs are left today. The page shows `app.real_model_runs_left` beside the checkbox and
disables it at 0.

The counts live in `intake_model_allowance` (day, visitor, used). Migration 0008 grants the app
role nothing on it; only the two `SECURITY DEFINER` functions, owned by the schema owner with a
pinned `search_path`, read or write it. `take_real_model_run` takes a transaction-scoped advisory
lock, so concurrent takes wait for each other's upload to commit and never pass either cap, and it
deletes earlier days' rows. `tests/intake/test_model_allowance.py` checks both caps under
concurrent uploads and that the app role cannot touch the table.
