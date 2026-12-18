---
title: 0003. Contracts between modules
date: 2026-12-16
status: accepted (records the contracts on main as of 2026-12-16)
implements: the target architecture in ADR 0001, one shared core with client seams, redaction before egress, and a guest review link with a signed token and redacted scope
tags: [adr, repo, intake, screening, sharing, scorecards, identity]
---

# 0003. Contracts between modules

## Context

[ADR 0001](0001-adopt-shared-talentflow-core.md) sets the layering: `core` holds ports, adapters
implement them, and `intake`, `screening`, `sharing` and `scorecards` never import each other.
That leaves one question per pair of modules that must still exchange data: what crosses, in
whose types, and which code is allowed to know both sides.

In the original plan (map #1), Phuc owned 04 and Slav owned 05 Guest Shortlist Links and 07 Blind
Scorecards, the `core/sharing` and `core/scorecards` modules, and co-owned the shared kernel with
Phuc. Each contract below was shaped so either side could change without the other. Phuc now owns
every module, and the contracts stay as they are.

## Decision

Each pair of modules meets at one port, declared in the core of the module that needs it. Only one
named joint adapter implements a port with code from both sides. Import contracts in
`pyproject.toml` fail `just lint` if any other file reaches across.

| Contract | Port | Only joint code | Ticket |
| :--- | :--- | :--- | :--- |
| Intake hands a CV to Screening | `ScreeningHandoff` and `Candidates` in `core/intake/ports.py`; `ScreeningInputs` in `core/screening/worker.py`; `JobSubjects` in `core/screening/review.py` | `adapters/postgres/screening_handoff/` | #10 |
| Screening releases a Shortlist to Sharing | `ScreeningApprovals` in `core/screening/review.py`; `ApprovedShortlists` in `core/sharing/projection.py` | `adapters/postgres/shortlists/approval.py` | #2, PR #41 |
| Screening asks a model for Evidence | `Inference` in `core/screening/inference.py` | `adapters/inference/screening/` | #3, PR #42; ADR 0006 |
| A Reviewer opens one Publication | `TokenVerifier` in `core/identity/ports.py`; the per-request grant check in `adapters/postgres/sharing/bound.py` | `adapters/identity/tokens.py` | #7, PR #59 |
| Scorecards snapshots a Candidate from a Shortlist | `PanelSources` in `core/scorecards/ports.py`; `ApprovedShortlists` in `core/sharing/projection.py` | `adapters/postgres/panel_sources/` | #25 |

### Intake to Screening

Intake admits a consented CV, then calls `ScreeningHandoff.request` with a `ScreeningRequest`
(Candidate, Requisition, requester, Client Pod, Confidentiality Tier, and the `ModelChoice` Intake
granted, which the joint adapter maps to the job's `ScoringModel`). The joint adapter inserts
the Screening Job on the upload's own connection, so the upload and its job commit together
([ADR 0002](0002-postgres-job-queue.md)). `committed()` runs only after that commit, so the
`screening.job_queued` event never reports a rolled-back upload.

The worker reads its input through `ScreeningInputs.load`, and pages read Candidate and
Requisition names through `JobSubjects`. `HandedOffInputs` and `HandedOffSubjects` answer both
from intake's `Candidates` read port. `Candidates` returns nothing for a Candidate the scope may not
read in full, so an Exclusivity Lock held by another Client Pod hides the CV from Screening too.

Why this shape: the schema depends one way, Screening to Intake (a Screening Job references its
upload with a deferred foreign key), and the code depends on neither. Each module speaks its own
types, and only `screening_handoff` translates, so either module can change its model without
editing the other.

### Screening to Sharing: the Shortlist

Screening's core declares `ScreeningApprovals.approve(scope, actor, job, expected_revision,
rationale)`. It names no Sharing concept. `PostgresShortlistApprovals` in
`adapters/postgres/shortlists/approval.py` implements it in one Recruiter-scoped transaction:

1. record the approval of the exact Disposition revision;
2. load the consented CV through intake's `Candidates`;
3. run guest Redaction (`Profile.guest`, which also removes employers);
4. write the guest-redacted projection, keyed by the source Shortlist (`ssl_`) and revision.

If the CV is missing, its PDF is unreadable or guest Redaction refuses, the transaction rolls back
and `approve` returns `ReviewFailure.release_refused`. No approval exists without its projection.

Sharing reads only that projection, through `ApprovedShortlists`: `ApprovedShortlist` holds ordered
`GuestCandidate`s with a neutral label and numbered `GuestPage`s, plus Tenant, Client Pod,
Requisition, tier, approver and the redaction profile, which is always `guest`. Publishing,
revoking, withdrawing and replacing stay in Sharing: a newer approved revision is a new projection,
and replacing or withdrawing revokes the old grant.

Why this shape: Sharing must never hold unredacted personal data, so it cannot run Redaction and
never imports `lib/redaction`. Doing the Redaction at approval time, in the approval's transaction,
means a Shortlist that cannot be made safe is never approved. Keeping the port in Screening's terms
means 04 works with Sharing deleted, and the contract `sharing and scorecards never reach
screening or intake` enforces it.

### The Inference port

`Inference.evaluate(pages, policy)` takes the `Profile.model` pages and the Requisition's criteria
and returns `Scored`, `Unusable` or `Unavailable`. A failure is never a low score. `verify` in the
same file is the only way to build an Evaluation: it checks every Evidence quote against its cited
page and assigns the Band. Unusable and Unavailable go to manual triage
(`job_outcome` in `core/screening/queue.py`).

Why this shape: the model is untrusted. Only redacted pages cross the port, and the core, not the
adapter, decides whether a result counts.

[ADR 0006](0006-openrouter-for-demos.md) settles a change that #62 builds: adapters return Evidence
and usage (cost, tokens, provider) instead of a score, one core function computes the score from
matched criterion points for every adapter, and the screening input carries the Confidentiality
Tier so the composition root can keep Tier 3 on the in-process mock. Until #62 merges, `Scored`
still carries a score and `ScreeningInput` has no tier.

### The guest token and revocation (05)

The Guest Review Link is a signed guest token: audience `talentflow-guest`, one Tenant, one
Publication (`shortlist_id`, `shl_`), its grant id as `jti`, and a lifetime of at most 72 hours
(`GUEST_REVIEW_LINK_LIFETIME_MAX` in `core/identity/model.py`). `JwtTokenVerifier.reviewer` proves
the token was issued and has not expired. It cannot know about revocation.

Sharing checks that on every request. `GET /guest/sharing/{token}` verifies the token, then
`BoundSharingStore.open_publication` reads the Publication and its exact grant in one statement
scoped to a `ShortlistScope`. A revoked grant is refused (404), and so is one past `expires_at` on
the database clock (410). There is no session or cookie, so a revoke takes effect on the next
request. Each Publication has one grant, and the token itself is never stored.

Why this shape: a stateless token alone cannot be revoked before it expires, and a session would
be a second credential to protect. Checking the grant row on each request costs one indexed join
and makes revoke immediate. Identity stays generic, and Sharing owns the issue and revoke calls,
as #7 settled.

### Scorecards (07) and Shortlists

Scorecards' core declares `PanelSources`: the Candidates on approved Shortlist revisions a
Recruiter may see, each a `PanelSource` with its guest-redacted pages, in Scorecards' own types.
`ApprovedPanelSources` in `adapters/postgres/panel_sources/` implements it over Sharing's
`ApprovedShortlists` port and nothing else. A Panel snapshots one `PanelSource` when the
Recruiter creates it, so a Reviewer only ever sees guest-redacted pages, and a later withdrawal
or replacement in Sharing does not change a Panel in progress.

Scorecards owns its own grant table, one scorecard grant per Panel assignment, at most 72 hours,
checked against the database clock on every request as 05's grant is. Revoking a Publication
does not revoke a scorecard grant. The guest token carries either a Shortlist scope (05) or a
Panel-assignment scope (07), never both, on the same guest audience, key and verifier: one guest
auth path. `JwtTokenVerifier.reviewer` returns a `ShortlistReviewer` for a `shortlist_id` claim
and a `PanelReviewer` for an `assignment_id` claim, which equals the `jti`; a token with both or
neither is refused. `GET /guest/sharing/{token}` refuses a `PanelReviewer` and
`/guest/scorecards/{token}` refuses a `ShortlistReviewer`, each with its 404 page. The scorecard
route then opens the assignment under its `AssignmentScope`, so the grant is checked on the
database clock on every request.

Why this shape: Scorecards must hold no unredacted personal data, like Sharing, so it takes pages
only from the projection that approval already redacted. Keeping the port in Scorecards' terms
means 07 works with Sharing's publication workflow deleted, and the import contract
`sharing and scorecards never reach screening or intake` also guards the joint adapter.

## Consequences

- A change that needs data from another module adds to that module's port, in the consumer's
  types, and to its one joint adapter. A new cross-module import fails `just lint`.
- The joint adapters are the only places that need both modules in mind. Review them with both
  sides' tests: `tests/test_shortlist_handoff.py`, `tests/screening/test_review.py`,
  `tests/screening/test_queue.py` and `tests/scorecards/test_panels.py`.
- The Inference port changes once more in #62. Retry, fallback and cost allowances stay out of the
  port until #40.
- 07 reads Shortlists only through `ApprovedShortlists`, and its scorecard grants reuse the guest
  token verifier rather than adding a second guest auth path.

## Rules CI enforces

| Rule | Check |
| :--- | :--- |
| Sharing and Scorecards never import Screening or Intake | import contract `sharing and scorecards never reach screening or intake` |
| Intake and Screening never import each other | import contracts `intake never reaches screening` and `screening never reaches intake` |
| Scorecards and Sharing adapters never import each other's module; only `adapters/postgres/panel_sources/` joins them | import contracts `scorecards adapters never reach sharing` and `sharing adapters never reach scorecards` |
| An approval without its guest projection never commits | `test_joint_approval_rolls_back_both_writes_after_projection_insert`, `test_model_safe_cv_can_still_refuse_guest_approval` |
| A Shortlist from another Client Pod is not listed | `test_seeded_picker_contains_only_eligible_revisions_in_each_recruiter_scope` |
| A revoked grant is refused on the next request; an expired one returns 410 | `test_a_revoked_grant_is_refused_on_the_very_next_request`, `test_an_expired_token_or_grant_is_refused` |
| Evidence must sit on its cited page | `test_any_unverifiable_evidence_makes_the_whole_result_unusable` |
| A Panel holds only guest-redacted pages the Recruiter may see | `test_panel_sources_list_only_guest_redacted_pages_the_recruiter_may_see` |
| A guest token carries one scope, and each guest route refuses the other's | `test_a_guest_token_carries_exactly_one_scope`, `test_each_guest_route_refuses_the_other_routes_token` |
