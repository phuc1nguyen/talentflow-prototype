---
title: Scorecards
date: 2026-12-17
tags: [agents, scorecards]
status: active
---

# Scorecards

Stage 07, Blind Scorecards and Structured Client Rubrics. The spec is
[#25](https://github.com/phuc1nguyen/talentflow-prototype/issues/25): its Resolution and the
owner's follow-up decisions. This guide covers the domain, storage, the scorecard grant on the
guest token, the pages, the events and the demo data.

## The shape

| Type | What it is |
|---|---|
| `Rubric` | One revision of a Requisition's criteria. Each `Criterion` has a key, a label and five written anchors, for ratings 1 to 5. |
| `PanelSource` | One Candidate on an approved Shortlist revision, with its guest-redacted pages. |
| `PanelView` | A Panel as its Recruiters see it. `revealed` is `None` while collecting, so the view holds no rating before the Reveal. Once revealed it is the `Revealed` Scorecards and Debriefs for the owner, and only the `Reveal` for any other Recruiter. |
| `Assignment` | One scorecard grant: a Reviewer label and an expiry at most 72 h after creation. Its id (`asg_`) is the guest token's `jti`. |
| `Scorecard` | One Reviewer's ratings, a `Rating` (1 to 5 and a `Reason`) per criterion in Rubric order, and the Rubric revision. |
| `Reveal` | When the Panel was revealed and why: `all_submitted` or `closed`. |
| `Debrief` | Hire or No-hire with a `Reason`, by the Panel's owner. A correction names the Debrief it supersedes. |
| `GuestPanel` | What a Reviewer sees: the redacted pages, the Rubric, their own Scorecard, and whether they can still submit. |

Build ratings with `ratings_for(rubric, mapping)`. It returns them in Rubric order and raises
`ValueError` unless the keys are exactly the Rubric's. Build a `Reason` at the form boundary.
It strips the text and raises unless 1 to 1000 characters remain.

## Ports

All three are in `core/scorecards/ports.py`. Failures are small StrEnums in
`core/scorecards/model.py`.

- `PanelSources`: `candidates(scope)` and `get(scope, source_shortlist_id, revision,
  candidate_id)`. The joint adapter `ApprovedPanelSources` in
  `adapters/postgres/panel_sources/` implements it over Sharing's `ApprovedShortlists`, so a
  Panel only ever holds guest-redacted pages ([ADR 0003](../adr/0003-module-contracts.md)).
- `Panels`, for a `RecruiterScope`: `rubric`, `create`, `list`, `view`, `close` and
  `record_debrief`. `create` snapshots the source and the Requisition's current Rubric, and
  returns `no_rubric` when the Requisition has none. It takes the New Panel form's
  `OperationKey`: the owner's second call with the same key returns the first Panel, or
  `conflict` when it names another Candidate or other Reviewers (the Panel stores the key,
  unique per owner). Only the creating Recruiter, the owner, gets the Scorecards from `view`,
  closes the Panel or records its Debrief; anyone else gets the `Reveal` only, or `not_owner`.
  `list` never carries Scorecards.
- `GuestPanels`, for an `AssignmentScope`: `open` and `submit`. An expired grant is `expired`, an
  unknown one `unavailable`. An exact retry of `submit` returns the stored Scorecard; a changed
  one, or a stale Rubric revision, is `conflict`. A Panel revealed before this Reviewer submitted
  answers `closed`.

`PostgresPanels` in `adapters/postgres/scorecards/` implements `Panels` and `GuestPanels`.

## Reveal and Debrief

A Panel is revealed when every assignment has a Scorecard, or when its owner closes it early.
It is computed, not stored: `app.scorecard_revealed_at(tenant, panel)` returns `closed_at`, else
the last `submitted_at` once every assignment has submitted, else NULL. After an early close,
`PanelView.did_not_submit` lists the missing assignments, and they can no longer submit.

`submit`, `close` and `record_debrief` take the Panel's advisory lock first. Exactly one
transaction observes the Reveal: the `Submitted.reveal` of the last Scorecard, or the `Reveal`
that `close` returns. That one transaction emits `scorecards.panel_revealed`.

Debriefs are append-only. Each Panel has one first Debrief, and each Debrief is superseded at
most once by one of the same Panel, so the trail is one chain. `Revealed.current_debrief` is its
unsuperseded end. `record_debrief` takes the current Debrief's id as `supersedes` (None for the
first) and answers `conflict` for anything else.

## Row-level security

Migration 0005 enforces blindness in Postgres, not only in Python:

| Table | A Recruiter reads | A Reviewer reads | Insert |
|---|---|---|---|
| `scorecard_rubrics` | the Tenant's | their Panel's revision | none; seeded |
| `scorecard_panels` | within Tenant, Client Pod and Clearance | their own Panel | Recruiter in reach; close only while not revealed |
| `scorecard_assignments` | those of Panels in reach | their own | only in the transaction that created the Panel |
| `scorecard_submissions` | those of Panels in reach | their own | the Reviewer's own, unexpired on the database clock, Panel not revealed |
| `scorecard_ratings` | only once the Panel is revealed | their own | with their submission, keys from the Rubric |
| `scorecard_debriefs` | those of Panels in reach | none | Recruiter, only once revealed, with the Panel's owner as actor |

A Reviewer cannot read the other assignments, yet their transaction must know their Panel and
whether it is revealed. `app.scorecard_assignment_panel()`, `app.scorecard_revealed_at` and
`app.scorecard_assignment_count`, which the Reveal event needs, are definer functions owned by `talentflow_panel_reader`, which reads only ids and times
([tenancy](tenancy.md#roles-and-migrations)). Row-level security lets any Recruiter in reach read
a revealed Panel's ratings. The owner check, for `view`'s Scorecards as for close and Debrief, is
in the adapter against the verified actor, because no actor setting reaches Postgres. The database
only requires a Debrief's `actor_id` to be its Panel's `owner_actor_id`.

## Events

`core/scorecards/events.py` builds them, and `PostgresPanels` emits each through the guarded
`EventSink` only after its transaction commits, as Sharing does. Every event carries the Tenant and
Client Pod in its context and `confidentiality_tier`, so the event console filters it by Clearance.
None carries a Reviewer label, a reason or a rating.

| Event | Trigger | Properties |
|---|---|---|
| `scorecards.panel_created` | `create_panel` | `panel`, `requisition`, `actor`, `assigned_count` |
| `scorecards.scorecard_submitted` | `submit_scorecard` | `panel`, `assignment`, `duration_sec` from the Panel's creation |
| `scorecards.panel_revealed` | `submit_scorecard` or `close_panel` | `panel`, `cause` (`all_submitted` or `closed`), `submitted_count`, `did_not_submit_count`, `duration_sec` from the Panel's creation to the Reveal |
| `scorecards.debrief_recorded` | `record_debrief` | `panel`, `debrief`, `actor`, `decision` (`hire` or `no_hire`), `supersedes` (a boolean) |

A replayed New Panel form, an exact retry of a Scorecard, a refused close and a refused Debrief
emit nothing. Exactly one `panel_revealed` exists per Panel, from the transaction that observed
the Reveal.

The #19 formulas, which the event console computes:

- Feedback wait per Candidate: `panel_revealed.duration_sec`, p50 and p95.
- Scorecards submitted before the Reveal: Σ `submitted_count` ÷ Σ (`submitted_count` +
  `did_not_submit_count`) over `panel_revealed`.

## Data

Rubrics are seeded, one per demo Requisition, in `scripts/seed_demo.sql`. `just seed-demo` also
runs `scripts/seed_demo_shortlist.py`, which approves one synthetic Shortlist with guest pages
for the Silico Recruiter in `pod_7p2m` (`seed_demo_shortlist`), so a Panel can be created without
screening a CV first. Tests take `seed_rubrics` and `RUBRIC_CRITERIA` from `tests/support.py`.
There is no Rubric editor.

## The guest token

A scorecard grant's link carries a guest token signed by `sign_scorecard_guest`: the guest
audience and key 05 uses, with `assignment_id` and `jti` both the assignment's `asg_` id, `iat`
and `exp` the grant's own issue and expiry times. `JwtTokenVerifier.reviewer` turns it into a
`PanelReviewer`, whose `scope` is the `AssignmentScope`. A token with a `shortlist_id` as well is
refused, and each guest route refuses the other's token with its 404 page
([identity](identity.md#recruiter-admin-and-guest-jwts)). The token is never stored: the Panel page
signs it from the grant row when it shows the links.

## Pages

`adapters/http/scorecards/` declares `RecruiterPages` (label Scorecards, in the navigation) and
`GuestPages`. `configure_scorecards` installs the ports and the guest signing key.

| Route | Who | What |
|---|---|---|
| `GET /scorecards/` | Recruiter | Panels in reach, with progress or Revealed. |
| `GET /scorecards/new` | Recruiter | Pick a Candidate from `PanelSources.candidates`; one Reviewer label per line. The form carries a fresh operation key. |
| `POST /scorecards/` | Recruiter | Create the Panel, then 303 to its page. A form to fix renders again with 422 and the input kept. |
| `GET /scorecards/{panel}` | Recruiter | Who submitted, and for the owner the unexpired Reviewer links, until the Reveal. Then the owner sees every Scorecard, "did not submit" for the rest, the Debrief form and the history; another Recruiter sees only that it is revealed. |
| `POST /scorecards/{panel}/close` | owner | Close early, then 303 back. Anyone else gets 403. |
| `POST /scorecards/{panel}/debrief` | owner | Record a Debrief, `supersedes` the current one's id, then 303 back. A stale form is 409; the same form sent twice is one Debrief. |
| `GET /guest/scorecards/{token}` | Reviewer | The guest-redacted pages and the Rubric with all five anchors, and the form; after submitting, their own Scorecard read-only. |
| `POST /guest/scorecards/{token}` | Reviewer | Submit, then 303 back. |

Create is post-redirect-get, and the operation key makes a second press of Create the same Panel.
The owner's Panel page shows each Reviewer's link with a Copy button (`static/copy.js`) while the
Panel is collecting and that grant is unexpired. No other Recruiter sees a link, and after the
Reveal nobody does.

Every guest request verifies the token, then calls `GuestPanels.open` under the token's
`AssignmentScope`. An expired token or grant renders the unavailable page with 410, an unknown or
forged one with 404. A Panel closed before this Reviewer submitted renders "This Panel has
closed" (409 on submit). The guest page never receives another assignment's Scorecard, the
Evaluation, a score, a Band or Evidence: `GuestPanel` has none of them. The access log prints
every `/guest/<module>/` token as `[redacted]`.

## Known limits

- Owner-only results are enforced in the adapter. Row-level security lets any Recruiter in reach
  read a revealed Panel's ratings; enforcing it in Postgres needs an actor setting in the
  transaction.
- Close is owner-checked in the adapter only. The `close_panel` policy admits any Recruiter in
  reach.
- A complete Scorecard, one Rating per criterion, is checked in core by `ratings_for`. The
  database checks each key against the Rubric, not that every criterion is rated.
- `app.scorecard_revealed_at(tenant, panel)` answers for any Panel id in the Tenant, not only
  Panels in reach. Panel ids are random 128-bit values.
- Reveal and close times are the transaction start (`current_timestamp`), not the commit.

## Not built yet

A revoke action for scorecard grants is out of this slice, and revoking a 05 Publication leaves
scorecard grants in place. Adding it later needs a `revoked_at` column on
`scorecard_assignments`, the definer functions changed to skip revoked assignments, a third
`RevealCause`, and a `new_assignment` policy relaxed to allow a reissue after creation.
