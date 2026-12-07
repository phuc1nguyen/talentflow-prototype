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

The local worker uses the starter text-layer PDF path. It applies the existing model redaction
profile before the deterministic mock receives text. The standalone mock documents its safe input
format, advisory bands and exact page citations. See [the intake guide](intake.md) and
[the Evaluation mock](../coursework/week3/evaluation-mock.md).
