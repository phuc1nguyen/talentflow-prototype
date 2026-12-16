---
title: Scorecards
date: 2026-12-06
tags: [agents, scorecards]
status: active
---

# Scorecards

The app serves Scorecards at `/scorecards/`. Open the assigned completed interview to
see the synthetic dossier and the rubric. Each reviewer supplies a rating of 1–5 and a brief
reason for each of the two criteria. An assigned reviewer can see the rubric and their own submitted answers.
An exact retry returns the stored submission. Changed answers or a different rubric revision
conflict. A correction requires a fresh authorized panel cycle.

Results open once all frozen assignments are complete. The configured debrief Recruiter sees
completion progress while the panel is pending. After reveal, the assigned reviewers and the
configured Recruiter can open both ratings and reasons. The Recruiter can then save one debrief.
An exact retry returns the saved decision. Debrief changes conflict.

**Assumed** for the local prototype. The dossier text is synthetic, reasons are capped at 500
characters, and the debrief also offers “Hold for more evidence” and “Do not advance.”

## Who signs in

The debrief Recruiter signs in with a recruiter token whose `sub` is the panel's debrief actor.
An assigned Reviewer has no credential yet: the scorecard grant on the 72 h guest token (#25)
will name one. Until then the `panel_reviewer` dependency names nobody, so the panel and submit
routes refuse a Reviewer with 401, and `tests/scorecards/test_stage07_http.py` overrides it to act
as each synthetic Reviewer. Nothing in the app seeds a panel; the tests seed one from
`tests/support.py`.

## Persistence and scope

The [domain interface](../../src/talentflow/core/scorecards/__init__.py) and
[Postgres adapter](../../src/talentflow/adapters/postgres/scorecards/__init__.py) read one scoped
panel snapshot. The [migration](../../migrations/versions/0005_scorecards.py) binds the Tenant,
Panel, Candidate, rubric revision and actor through composite keys. The transaction derives the
reviewer scope, or the configured debrief actor from the verified recruiter token. See
[Identity](identity.md) and [Tenancy](tenancy.md).

A dedicated Postgres trigger role checks the exact assignments after locking the panel at read
committed. Its transaction commits the submission, progress and any reveal together. The app
login can submit and record a debrief within row-level policy. Panel updates and assignment,
submission and debrief edits are unavailable to that login.

Run `uv run --locked pytest tests/scorecards tests/tenancy` for the rubric, role, concurrency,
HTTP and migration checks.
