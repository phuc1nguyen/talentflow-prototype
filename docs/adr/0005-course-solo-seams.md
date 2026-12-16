---
title: 0005. Bound the solo TalentFlow workflow interfaces
date: 2026-12-06
status: accepted for coursework
implements: Stage 04 to Stage 05 handoff for course ADR-2026-001 and the Stage 07 course review exercise
tags: [adr, repo, screening, sharing, scorecards]
---

# 0005. Bound the solo TalentFlow workflow interfaces

Adopted for the Week 3 solo coursework branch. Baseline `1fcd471583bf42ef7bed104a8dfb53666d71817c`.

One course app serves two synthetic Tenant configurations. The standalone Tenant requires a matching Client Pod and leads the no-seat Shortlist demo. The integrated Tenant applies Clearance and leads the blind panel demo. The Stage 04 plan exercises both configurations separately. The integrated Tenant also has a separate Stage 05 Shortlist read grant to verify the grant's scope. The seeded panel starts from a completed interview. These decisions apply to the isolated course branch and leave enterprise integrations and upstream adoption for separate review. [ADR 0001](0001-adopt-shared-talentflow-core.md) · [ADR 0002](0002-postgres-job-queue.md) · [ADR 0004](0004-server-rendered-pages.md).

## Shortlist release

Sharing owns a small interface that lists and reads eligible approved Shortlist revisions. A joint Postgres adapter gives the standalone seed and the live screening flow the same projection and eligibility checks. One live transaction rechecks the expected revision and verified Recruiter, writes screening approval and writes the guest-safe projection. Each writer uses its own tables. Native `Profile.guest` Redaction runs before the projection is emitted. A refusal rolls back approval and leaves the saved Disposition available for correction, with zero release-ready output. A new edit needs its own approval. This keeps raw CVs, source evidence, identifying data and advisory Evaluations upstream while the release path works with only approved, numbered redacted pages and safe display fields.

Publishing reads and locks the exact approved revision, then persists an immutable publication and the first grant. Source Shortlist, publication and grant have distinct identities. A matching retry returns saved state. Conflicting use of the same key returns `409`. A newer draft leaves the publication active. Withdrawal and replacement revoke the old grants and sessions. Reissue retains the publication and replaces the grant. These changes are transactional.

One no-seat Reviewer opens a synthetic candidate's redacted pages by explicitly exchanging a one-time signed invitation on POST. The GET confirmation spends nothing and displays neither document data nor a credential. After redemption the browser has a short-lived, separately typed continuation cookie and a credential-free view URL. Each view checks the persisted session and the active grant scoped to that publication. Keep the 72-hour maximum for invitations. The local actor and guest continuation sessions use an **Assumed** 15-minute absolute TTL, with continuation capped by grant expiry. Apply separate verification, host-only cookies, exact Origin and bound form checks on writes. The guest confirmation has a same-origin browser/nonce check for the null-Origin case. Only the opt-in loopback listener enables synthetic sign-in. The server derives actor authority from its registry, and existing bearer callers retain their scope-only contract.

## Screening and panel decisions

Screening admits a consented, scoped PDF and queues work before returning `202`. Same actor and operation key with the same authorized input returns the original job. Conflicting reuse returns `409`. A scoped Postgres worker claims a lease, loads the input under the requester scope, and commits one Evaluation only while it owns the active lease. Actual PDF pages drive a deterministic mock behind the Inference port after `Profile.model` Redaction. The port returns a scored, unusable or unavailable result, and a failure never becomes a low score. The result includes matched Requisition criteria with page evidence and missing criteria. Each piece of evidence pairs an original one-based PDF page number with a quote that must appear on that `Profile.model` page after NFC normalization and whitespace collapsing, or the whole result is unusable. The core assigns the Band from a 0 to 1 score. Unusable and unavailable results go to manual triage without retry. Redaction stays one-way with no PII marker-to-original mapping. Unreadable or unsafe input goes to manual triage. The Recruiter owns the Disposition and separately approves the exact Shortlist revision. An Evaluation cannot reject, advance or publish a Candidate or send a rejection notification.

Stage 07 binds scorecard access to a Reviewer actor's persisted assignment within an exact panel, Candidate and rubric revision. A Shortlist read grant allows access only to its own publication. The **Assumed** rubric uses two anchored criteria, scale 1–5 and a short reason for each. Submissions are immutable. Under the **Assumed** all-assigned-submit rule, a missing submission keeps the panel blind. Before reveal, assigned reviewers can see only their own submitted answers. The second required submission atomically reveals results to assigned reviewers and the authorized debrief Recruiter. The required completion rule keeps peer answers hidden when an assignment is still pending. The scoped Recruiter records the debrief decision and reason. A narrowly privileged database role owns the reveal transition. The app's non-owner role and forced row-level policies enforce read/write scopes across the workflows.

## Case deviations and reversal triggers

| Area | Coursework choice | Revisit when |
| --- | --- | --- |
| PostgreSQL | Local PostgreSQL 16 follows the repository test substrate. The case references PostgreSQL 15. | The course app targets the case's database version, production schema or load. |
| Inference | Real page extraction and Redaction feed a deterministic in-process mock through the Inference port. The repository's Postgres queue hosts async jobs. The case describes vector retrieval and tiered inference. | A real model or retrieval adapter needs evaluation of evidence quality, tenant isolation, data egress, cost and load. |
| Token audiences | Keep `talentflow` for recruiter bearer and `talentflow-guest` for the invitation, compared with case audience `ats-guest`. Use `talentflow-guest-session` for continuation and an **Assumed** `talentflow-course-session` for the local actor. | An issuer, audience or consumer migration is required. |
| Identity | One-time local credentials and signed actor cookies serve the loopback demo. Enterprise SAML/OIDC and bank VDI remain outside its proof. | Real reviewers, federation, enterprise session controls or non-loopback use enter scope. |
| Evaluation bands | `shortlist` ≥0.75, `review` ≥0.45 and <0.75, `triage` <0.45. The case product guide has four labels. Failures have no Evaluation and enter human triage. | The product adopts a different calibrated routing policy or governed display. |

Revisit the release interface for a new redaction policy or upstream adoption, with seed/live equivalence, unauthorized data, refusal, revocation and retry checks repeated. Revisit panel authority for changed participation, missing-reviewer or edit rules. The [coursework index](../coursework/week3/README.md) links the implemented flows and their separate replay and validation evidence.

## Source pointers

- `05_tech_sandbox/adrs/ADR-2026-001_shared_talentflow_core.md` (ADR-2026-001, Nov 26 draft, sections 2.1, 2.3, 2.5) and Week 2 Artifact 7 (ADR-2026-001, Nov 29 proposal, p. 1, Decision).
- `05_tech_sandbox/5.4_security_compliance_nfrs.md` (SEC-NFR-2026-5.4, sections 2–3), `03_product_gov/3.3_brand_trust_and_design_system.md` (DOC-GOV-2026-3.3, sections 4.1, 5.2) and `05_tech_sandbox/sandbox/ai_kit/safety_and_fallback_rules.md` (GOV-AI-SAFE-2026-5.5, section 4).
- Session 6 Combined Flows Handout (Stages 04, 05 and 07).
