---
title: Intake
date: 2026-12-06
tags: [agents, intake, postgres]
status: active
---

# Intake

Intake owns the Requisition, the CV bytes and filename, and the consented upload. The local
course app accepts one PDF in a multipart request from a signed recruiter session. The form
uses the shared origin and nonce guard. Consent is an explicit timestamp with an offset.
Structured names are normalized and have accent-free variants for redaction. Intake keeps
the original file bytes upstream and only queues after validating the request.

One scoped database transaction selects the Requisition, reserves an operation receipt, records
the CV and freezes the Requisition policy, then enqueues through the screening adapter on the same
connection. The operation key is unique to a Tenant and verified actor. Its fingerprint covers
the Requisition, policy version, file bytes, filename, normalized name, tier and consent instant.
An exact retry returns the existing job. An authorized change returns a conflict, and a retry
whose prior receipt is outside current scope fails closed. The database enforces Tenant, Client
Pod and Clearance on each persisted row. Each distinct operation has its own CV row.

The upload answers `202 Accepted` with the job status URL. In the browser, the receipt and the
job status page load the `/intake/jobs/{job_id}/state` partial. While the job is queued or
running, the partial polls itself every 2 seconds with htmx. A completed or manual-triage job
renders without the polling attributes, so polling stops.

The intake adapter implements screening's consented input read port. It loads the input and the
frozen policy under the requester scope. The original filename and optional tier-3
fixture clearance marker stay in Intake and are excluded from the worker input.
See [the screening guide](screening.md) and
[the Evaluation mock](../coursework/week3/evaluation-mock.md).
