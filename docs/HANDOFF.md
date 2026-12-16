# Handoff

For the next contributor or agent who picks up this repo. It covers what the other docs do not:
where each stage stands, where to start, what to take next, and how to run the demo.

Read these first; this page does not repeat them:

- [AGENTS.md](../AGENTS.md): what the repo is, public and synthetic data only, `just sync` and
  `just ci`, the layout and import contracts, ownership and CODEOWNERS, the one-ticket workflow and
  commit rules, where decisions live, how to cite the data room, and the definition of done.
- [README.md](../README.md): the stack, the architecture sketch, and how to run the app locally.
- [Map #1](https://github.com/phuc1nguyen/talentflow-prototype/issues/1): the plan, the settled
  Notes and one line per closed ticket.

In the original plan, Phuc owned 04 CV Screening, and Slav owned 05 Guest Shortlist Links and 07
Blind Scorecards, the `core/sharing` and `core/scorecards` modules, and co-owned the shared kernel
with Phuc. Phuc now owns every module. Route every decision to Phuc.

## Where each stage stands

| Stage | State | Guide |
| :--- | :--- | :--- |
| 04 CV Screening | Done. Intake lists Sample CVs, the worker screens them with the deterministic mock model, and the Recruiter records a Disposition and approves a Shortlist revision. | [intake](agents/intake.md), [screening](agents/screening.md), [redaction](agents/redaction.md) |
| 05 Guest Shortlist Links | Done, and back in the navigation as **Sharing**. Publish, revoke, and withdraw or replace on a new revision. The Guest Review Link is the 72-hour guest token, checked against its grant on every request. | [sharing](agents/sharing.md) |
| 07 Blind Scorecards | Under development and hidden from the navigation. The module predates the #25 resolution and gets reworked to match it. | [scorecards](agents/scorecards.md) |

The shared kernel is `core/identity`, `core/tenancy` and `core/telemetry`; their guides are
[identity](agents/identity.md), [tenancy](agents/tenancy.md) and [telemetry](agents/telemetry.md).
Pages follow [the pages guide](agents/pages.md).

## Where to start

1. Run `just sync` and `just ci`. A green `just ci` means Docker works, since the tests start
   Postgres 16 through testcontainers.
2. Run the demo below once, so you have seen 04 and 05 working before you change them.
3. Read [ADR 0003](adr/0003-module-contracts.md). It lists each contract between modules, the one
   file allowed to know both sides, and why each has its shape. Most bugs that cross a module
   boundary belong in one of those joint adapters.
4. Take the next ticket from the list below, and read the guide for every module it touches.

## Module contracts

[ADR 0003](adr/0003-module-contracts.md) records them. In short:

- Intake to Screening meet only in `adapters/postgres/screening_handoff/`.
- Screening to Sharing meet only in `adapters/postgres/shortlists/approval.py`, which approves and
  writes the guest-redacted projection in one transaction.
- Screening calls a model only through the `Inference` port in `core/screening/inference.py`.
- A Reviewer reaches one Publication only through the guest token and the grant check in
  `adapters/postgres/sharing/bound.py`.
- Scorecards may read Shortlists only through Sharing's `ApprovedShortlists` port.

## Open tickets, in a suggested order

1. [#62](https://github.com/phuc1nguyen/talentflow-prototype/issues/62), OpenRouter behind the
   Inference port: in progress. Its handoff comment is the spec, with [ADR 0006](adr/0006-openrouter-for-demos.md).
   It changes the port: adapters return Evidence and usage, the core computes the score, and the
   screening input carries the tier.
2. [#40](https://github.com/phuc1nguyen/talentflow-prototype/issues/40), retry, BM25 fallback,
   circuit breaker and Tenant cost allowance. Build it on #62's port, not the current one.
3. [#8](https://github.com/phuc1nguyen/talentflow-prototype/issues/8), the mock services under
   compose with OpenAPI. Map #1 settled that tests use in-process fakes and one compose smoke test
   runs in CI.
4. [#9](https://github.com/phuc1nguyen/talentflow-prototype/issues/9), the fixture generator and
   committed PDFs, including the 07 panels.
5. [#19](https://github.com/phuc1nguyen/talentflow-prototype/issues/19), the telemetry events and
   formulas behind each impact statement. 04's events are built; 05 and 07 have none yet.
6. [#20](https://github.com/phuc1nguyen/talentflow-prototype/issues/20), the live event console. It
   needs #19's event set.
7. The 07 rework to match [#25](https://github.com/phuc1nguyen/talentflow-prototype/issues/25): a
   BARS Rubric per Requisition, a blind Panel, Reveal, a locked Debrief and a scorecard grant on the
   guest token. Put 07 back in the navigation only when it matches.
8. [#51](https://github.com/phuc1nguyen/talentflow-prototype/issues/51), the per-Tenant Admin:
   deferred. The sign-in picker already lists the two Admins, disabled.

[#49](https://github.com/phuc1nguyen/talentflow-prototype/issues/49), a locked Candidate's tier
and CV hash readable by other Client Pods, was fixed in PR #67.

## Fixtures and tests

- **A database per test.** `tests/conftest.py` starts one Postgres 16 container per run, migrates a
  template database once as the schema owner, and gives each test a fresh copy through the
  `postgres` fixture. `database` wraps it in the app's `Database` seam, connected as a member of
  `talentflow_app`. Token signing keys are generated once per run (`token_keys`).
- **Seeding.** `tests/support.py` holds the synthetic Tenants, Client Pods and actors (`ACTORS`),
  the Requisitions (`seed_requisitions`), the 07 Panel (`seed_scorecard_panel`), and helpers to
  build the app (`app_settings`), sign tokens (`recruiter_token`) and sign a test browser in
  (`sign_in`). The 05 Shortlist fixtures live in `adapters/postgres/shortlists/seed.py`.
- **The model.** Tests and CI use `DeterministicInference` in `adapters/inference/screening/`. No
  test calls a real model unless #62's live test finds its key set.
- **Where tests go.** A module's tests go in `tests/<module>/`. Tests that cross modules sit at the
  top of `tests/`, such as `tests/test_shortlist_handoff.py`.

## Demo runbook for 04 and 05

Needs Docker, uv and just. Everything is synthetic.

```sh
just db          # start or reuse the talentflow-db Postgres container on 127.0.0.1:55432
just migrate     # migrate it to the latest revision
just seed-demo   # the demo Client Pods and one Requisition per demo account
just dev         # serve the app on port 8090
```

In a second shell, run the worker, or no CV gets screened:

```sh
just worker --scope ten_silico:pod_7p2m:2 --scope ten_silico:pod_8v6n:2 \
  --scope ten_carbon_bank::3 --scope ten_carbon_bank::2
```

A worker claims only the jobs of the scopes it was given, so keep one `--scope` per demo
Recruiter. `just dev` listens on every interface by default; set `HOST=127.0.0.1` to keep it
local.

**04 CV Screening**

1. Open `http://127.0.0.1:8090/sign-in` and pick the Silico Recruiter in `pod_7p2m`. Its
   Requisition is `req_2c7hn5q8`, the path the tests cover.
2. Open **Intake**, tick consent on a Sample CV and press **Screen this CV**.
3. Open **Screening** and the finished job. The CV pages sit beside the Evaluation and its
   Evidence.

**05 Guest Shortlist Links.** The seed has no Shortlists, so make one live first.

1. On the finished job, record a Disposition of **Shortlist** with a rationale, and save it. A low
   or insufficient Band needs at least 20 characters.
2. Under **Shortlist approval**, enter a rationale and press **Approve revision N**. This writes the
   guest-redacted projection.
3. Open **Sharing**, expand the approved Shortlist and press **Publish Shortlist**.
4. Copy the Guest Review Link at once. It is shown only once and is never stored.
5. Open it in a private window. It shows the guest-redacted pages with neutral labels.
6. Back in **Sharing**, press **Revoke link**. The next visit to the link shows "Shortlist
   unavailable".

Sign out and pick another account to show isolation: a Shortlist from another Client Pod or Tenant
does not appear in **Sharing**. That is intended.

To start over, `docker rm -f talentflow-db`, then run `just db`, `just migrate` and `just seed-demo`
again.
