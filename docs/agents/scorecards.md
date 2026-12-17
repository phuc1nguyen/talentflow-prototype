---
title: Scorecards
date: 2026-12-17
tags: [agents, scorecards]
status: active
---

# Scorecards

Stage 07, Blind Scorecards and Structured Client Rubrics. The spec is
[#25](https://github.com/phuc1nguyen/talentflow-prototype/issues/25): its Resolution and the
owner's follow-up decisions. This guide covers the domain and storage. The guest scorecard grant
on the token, the pages and the events come in later PRs, and they call the ports below.

## The shape

| Type | What it is |
|---|---|
| `Rubric` | One revision of a Requisition's criteria. Each `Criterion` has a key, a label and five written anchors, for ratings 1 to 5. |
| `PanelSource` | One Candidate on an approved Shortlist revision, with its guest-redacted pages. |
| `PanelView` | A Panel as its Recruiters see it. `revealed` is `None` while collecting, so the view holds no rating before the Reveal. |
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
  returns `no_rubric` when the Requisition has none. Only the creating Recruiter, the owner,
  closes the Panel or records its Debrief; anyone else gets `not_owner`.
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
that `close` returns. A later event for the Reveal emits from that one result.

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
whether it is revealed. `app.scorecard_assignment_panel()` and `app.scorecard_revealed_at` are
definer functions owned by `talentflow_panel_reader`, which reads only ids and times
([tenancy](tenancy.md#roles-and-migrations)). The owner check for close and Debrief is in the
adapter, against the verified actor, because no actor setting reaches Postgres. The database only
requires a Debrief's `actor_id` to be its Panel's `owner_actor_id`.

## Data

Rubrics are seeded, one per demo Requisition, in `scripts/seed_demo.sql`. Tests take
`seed_rubrics` and `RUBRIC_CRITERIA` from `tests/support.py`. There is no Rubric editor.

## Known limits

- A revealed Panel's ratings are not owner-only. `Panels.view` and row-level security give them
  to any Recruiter in reach, so an owner-only rule belongs in the adapter, and enforcing it in
  Postgres needs an actor setting in the transaction.
- Close is owner-checked in the adapter only. The `close_panel` policy admits any Recruiter in
  reach.
- A complete Scorecard, one Rating per criterion, is checked in core by `ratings_for`. The
  database checks each key against the Rubric, not that every criterion is rated.
- `app.scorecard_revealed_at(tenant, panel)` answers for any Panel id in the Tenant, not only
  Panels in reach. Panel ids are random 128-bit values.
- Reveal and close times are the transaction start (`current_timestamp`), not the commit.

## Not built yet

The guest token's scorecard permission, the guest and Recruiter pages, and the `scorecards.*`
events. A revoke action for scorecard grants is out of this slice, and revoking a 05
Publication leaves scorecard grants in place. Adding it later needs a `revoked_at` column on
`scorecard_assignments`, the definer functions changed to skip revoked assignments, a third
`RevealCause`, and a `new_assignment` policy relaxed to allow a reissue after creation.
