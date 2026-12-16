---
title: Intake
date: 2026-12-06
tags: [agents, intake, postgres]
status: active
---

# Intake

Intake owns the Requisition, the CV bytes and filename, and the consented upload. The app
accepts one PDF in a multipart request from a signed-in Recruiter, whose token's `sub` becomes
the uploading actor. A cookie-authenticated upload must come from the app's own origin. Consent is an explicit timestamp with an offset.
Structured names are normalized and have accent-free variants for redaction. Intake keeps
the original file bytes upstream and only queues after validating the request.

A Candidate is held once per Tenant, found by the sha256 of its CV. The same PDF uploaded twice in
one Tenant, from any Client Pod, is one Candidate with two uploads and two Screening Jobs. The
Candidate is two tables, as [the tenancy guide](tenancy.md#locked-candidates) describes:
`intake_candidates` (id, Confidentiality Tier from 1 to 3, CV sha256) and
`intake_candidate_details` (the CV bytes and the name in parts with accent-free forms). The
`intake_candidate_directory` view lists every Candidate within Clearance with `locked_at` and
`locked`. It has no skills or seniority yet, because nothing extracts them from a CV.

One scoped transaction selects the Requisition and checks the operation receipt. It then finds
or creates the Candidate, asks the `ScreeningHandoff` port in `core/intake/ports.py` for a
Screening Job, and records the upload with that job id. The upload row is the receipt: it holds
the operation key, the fingerprint, the consent, the filename and the frozen Requisition policy.
The operation key is unique to a Tenant and verified actor. Its fingerprint covers the
Requisition, policy version, CV sha256, filename, normalized name, tier and consent instant. An
exact retry returns the existing job. An authorized change returns a conflict, and a retry whose
prior receipt is outside current scope fails closed. A CV already held with another tier or
name is a conflict. A CV held above the Recruiter's Clearance, or locked by another pod, is
unavailable. A refused or lost attempt rolls back to a savepoint, so it leaves no Candidate, job
or upload.

Intake imports nothing from Screening; an import contract fails `just lint` otherwise.
`adapters/postgres/screening_handoff/` implements the hand-off on the upload's connection, and
answers Screening's input port from Intake's `Candidates` port, which reads the consented CV and
frozen policy for a job under the requester's scope. The filename and the optional tier-3
fixture clearance marker stay in Intake. See [the screening guide](screening.md).
