# Start, replay and reset the prototype

Use a local checkout with Python 3.14, `uv`, `just`, Docker and a browser. Start Docker and
install the locked dependencies from the repository root.

```sh
just sync
```

Use a fresh name for each replay. Every database is a separate local PostgreSQL 16 profile.
`just demo` starts the app listener and the Stage 04 screening worker against the sourced
profile. Ctrl-C stops both. Run one `just demo` per checkout at a time and stop it before
changing profiles. If port 8090 is already in use, prefix `just demo` with a free loopback
port, such as `PORT=8095`, and change the port in the browser URL.

Open [local sign-in](http://127.0.0.1:8090/sign-in) after each startup. The alias values in the
ignored `.keys/course-credentials.json` file are one-time codes. Use a separate browser profile
or browser context for each role. Stop and restart the listener to get fresh actor codes.
Keep the generated keys, codes and one-time Guest Review Links local.

## Seeded Stage 05 · Silico and the Carbon Bank comparison

```sh
just db-up week3-seeded-silico
source .keys/demo-week3-seeded-silico.env
just migrate
just seed-stage05
just demo
```

1. Sign in as `SI_RECRUITER`, open **Sharing** and preview the approved revision. Select
   **Publish Shortlist** and inspect the saved publication.
2. Open its **Guest Review Link** in an independent signed-out profile and confirm the
   invitation. Reload the credential-free guest view. Compare the redacted pages to the
   preview. Revoke the link as the Recruiter and reload the guest view to see the denial.
3. For the Carbon Bank comparison, stop the Silico listener. Run `just db-up week3-seeded-carbon`,
   source `.keys/demo-week3-seeded-carbon.env`, run `just migrate`, then run
   `just seed-stage05-carbon` and `just demo`. Sign in as `CB_T2`, publish the seeded revision
   and open it as a guest in a fresh profile.

These two replays start from approved, guest-safe projections. See the
[Sharing guide](../../agents/sharing.md) for the replacement seed, reissue and withdrawal.

## Stage 04 · Both pilot configurations

```sh
just db-up week3-screening
source .keys/demo-week3-screening.env
just migrate
just seed-demo
just demo
```

Follow the [four-page PDF walkthrough](evaluation-mock.md#four-page-cv-and-human-review-replay).
Upload the high-fit PDF as `SI_RECRUITER` at tier 1. The upload returns **CV accepted** with
the job at **Queued**. The status updates on its own to **Completed** or **Manual triage**
within a few seconds. Open the finished review, check the page 3 citation and missing
qualification, save a **Shortlist** Disposition and approve revision 1. Compare the changed
and low-fit fixtures with one upload each.

Repeat the high-fit review as `CB_T3` at tier 3.
Use `CB_T2` in a separate browser profile to check denial on the tier-3 review. The full
[fixture inventory](../../../tests/screening/fixtures/README.md) identifies the refusal case.

## Live Stage 05 · Silico upload to guest view

```sh
just db-up week3-live-silico
source .keys/demo-week3-live-silico.env
just migrate
just seed-demo
just demo
```

Follow the [live handoff](evaluation-mock.md#live-screening-to-guest-review). Start from the
empty Sharing picker. Use the [live positive PDF](../../../tests/screening/fixtures/fixture-s05-live-approved-cv.pdf)
and wait for its status to reach **Completed**. In **Screening**, save a **Shortlist**
Disposition and approve its exact revision to create the first guest-safe projection.
Publish that revision, redeem in a separate no-seat profile and reload. Then upload and process the
[guest refusal PDF](../../../tests/screening/fixtures/fixture-s05-live-held-cv.pdf). Save a new
human Disposition and try to approve it. The review retains the Disposition and provides
correction guidance. The refused revision stays out of the picker.

## Stage 07 · Carbon Bank panel

```sh
just db-up week3-panel
source .keys/demo-week3-panel.env
just migrate
just seed-stage07
just seed-stage05-carbon
just demo
```

1. Sign in as `CB_REVIEWER_A` and `CB_REVIEWER_B` in separate profiles. Open **Scorecards**
   for the seeded completed interview. A submits both criterion ratings and reasons. Confirm
   that B sees the rubric with peer answers hidden.
2. B submits both ratings and reasons. Refresh as A and choose **View panel results** to see
   both submissions. Sign in as `CB_DEBRIEF` in a third profile, record the debrief with a rationale, and reload.
3. As `CB_T2`, publish the separate Carbon Bank Stage 05 control. Redeem in another profile
   and confirm that this guest can read its packet. In the same guest profile try the panel
   and its results link. The guest receives a denial. See the
   [Scorecards guide](../../agents/scorecards.md) for the assigned and unassigned controls.

## Standalone simulators and quality checks

Follow the [standalone HTTP walkthrough](standalone-simulators.md) for both mock services.
The [Evaluation mock](evaluation-mock.md#run-locally) can also run in its own process.

From the repository root with Docker running, replay the quality gates.

```sh
just ci
uv run --locked codespell docs/coursework
uv run --locked alembic heads
```

The migration graph should have one head, `0006`.

## Reset one synthetic database

The database persists across listener restarts. To start over, stop `just demo` and any
separate worker for the profile. Replace the example name below with the exact synthetic
profile you intend to erase. This removes that profile's Docker container and volume.

```sh
just db-reset week3-live-silico
```

Then run the startup block for that same workflow. The
[database profile script](../../../scripts/local_demo_db.py) documents the local mechanics.
