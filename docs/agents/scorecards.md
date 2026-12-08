---
title: Scorecards
date: 2026-12-06
tags: [agents, scorecards]
status: active
---

# Scorecards

The course listener serves Scorecards at `/scorecards/`. Open the assigned completed interview to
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

## Local replay

1. Start a synthetic database using the [local course demo](../../README.md#run-the-local-coursework-demo)
   instructions and migrate to head. Run `just seed-stage07` in that profile, then start `just demo`.
2. Use separate Chrome profiles for `CB_REVIEWER_A`, `CB_REVIEWER_B` and `CB_DEBRIEF`. Sign in and
   open **Scorecards**. Submit A, verify B sees progress and the blank form, then submit B.
3. Open **View panel results** as the debrief Recruiter and record the decision and reason.
   Restart the listener with the same database and signing keys and reload the saved result.
4. In a fresh profile, pair the panel seed with `just seed-stage05-carbon`. Publish the Carbon
   Bank control Shortlist as `CB_T2` and confirm a separate guest can open it. Its session has no
   Stage 07 access. A signed-in `CB_UNASSIGNED` can also check the assignment boundary.

The Stage 07 seed preserves any saved scorecards and debrief on repeat. Use a fresh synthetic
profile to rehearse the reveal again. The panel and the Stage 05 control share the pinned
Candidate and Requisition references. They use separate access rules. The panel is independent
of Stage 04. The [Sharing guide](sharing.md) describes the Stage 05 control.

## Persistence and scope

The [domain interface](../../src/talentflow/core/scorecards/__init__.py) and
[Postgres adapter](../../src/talentflow/adapters/postgres/scorecards/__init__.py) read one scoped
panel snapshot. The [migration](../../migrations/versions/0005_scorecards.py) binds the Tenant,
Panel, Candidate, rubric revision and actor through composite keys. The transaction derives the
reviewer scope or the configured debrief actor from the verified course session. See
[Identity](identity.md) and [Tenancy](tenancy.md).

A dedicated Postgres trigger role checks the exact assignments after locking the panel at read
committed. Its transaction commits the submission, progress and any reveal together. The app
login can submit and record a debrief within row-level policy. Panel updates and assignment,
submission and debrief edits are unavailable to that login.

Run `uv run --locked pytest tests/scorecards tests/tenancy` for the rubric, role, concurrency,
HTTP and migration checks.
