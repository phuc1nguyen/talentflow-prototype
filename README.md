# TalentFlow prototype

The shared core of TalentFlow, an applicant tracking system, serving two pilot Tenants, Carbon Bank and Silico, from one codebase. It is built on synthetic data only.

## Why it exists

Both pilots need the same fixes: tenant isolation that holds, CV scoring that reads every page off the request thread, and a way to show candidates to reviewers without exposing personal data. This repo builds those fixes once, as the baseline for three stages:

- **04 CV Screening** (Phuc): score a batch of CVs against a Requisition and route each Evaluation to human review.
- **05 Guest Shortlist Links & Native CV Anonymizer** (Slav): share a redacted Shortlist with a reviewer who has no account.
- **07 Blind Scorecards & Structured Client Rubrics** (Slav, after 05): reviewers score candidates against a rubric without seeing each other's scores.

The architecture follows a course decision (ADR-2026-001) whose evidence comes from a private course data room. Neither is in this repo; [docs/adr/](docs/adr/) restates what this repo adopts and where it deviates.

## Stack

- Python 3.14, [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/).
- FastAPI, with server-rendered Jinja2 and htmx pages.
- SQLAlchemy Core, psycopg 3 and Alembic.
- Postgres 16 with row-level security on every tenant table, and a Postgres job queue instead of Redis.
- Quality: ruff, strict pyright, import-linter, codespell and pytest; Postgres tests on testcontainers.

## Architecture at a glance

```text
adapters/  HTTP, Postgres, telemetry sinks        <- the edges
   |
core/      intake  screening  sharing  scorecards <- modules, never importing each other
           identity  tenancy  telemetry           <- shared kernel
   |
lib/       redaction                              <- imports nothing from the app
```

The core holds the domain logic and its ports, and imports no framework or database driver. Adapters implement the ports, and `src/talentflow/__main__.py` wires them together. The import contracts in `pyproject.toml` fail CI when a dependency points the wrong way.

| Owner | Modules |
| :--- | :--- |
| Phuc ([@phuc1nguyen](https://github.com/phuc1nguyen)) | every module: intake, screening, redaction, sharing, scorecards, the shared kernel, migrations, CI, docs |

In the original plan ([map #1](https://github.com/phuc1nguyen/talentflow-prototype/issues/1)), Slav owned **05 Guest Shortlist Links & Native CV Anonymizer** and **07 Blind Scorecards & Structured Client Rubrics**, the sharing and scorecards modules, and co-owned the shared kernel with Phuc. Phuc now owns them.

## Run it locally

You need [uv](https://docs.astral.sh/uv/), [just](https://just.systems/) and Docker. Every step uses synthetic data only. Run `just` with no arguments to list every recipe.

### 1. Install

```sh
just sync   # install the locked dependencies and Playwright's Chromium
just ci     # optional: format check, lint, import contracts, strict type-check, tests
just eval   # optional: score the 30-case golden set with the mock and rewrite evals/golden/REPORT.md
```

The tests drive the pages in headless Chromium. On Linux, Chromium needs system libraries, and `uv run playwright install-deps chromium` installs them with sudo.

### 2. Set up the database

```sh
just db         # start or reuse the talentflow-db container on 127.0.0.1:55432
just migrate    # migrate it to the latest revision
just seed-demo  # add the demo Client Pods, a Requisition and Rubric per demo account, and one approved Shortlist
```

Each command is safe to run again. To run a second database beside the first, set `TALENTFLOW_DB_CONTAINER` and `TALENTFLOW_DB_PORT`.

### 3. Start the app and the worker

Run each in its own terminal:

```sh
just dev
```

```sh
just worker --scope ten_silico:pod_7p2m:2 --scope ten_silico:pod_8v6n:2 \
  --scope ten_carbon_bank::3 --scope ten_carbon_bank::2
```

`just dev` serves the app on port 8090. It listens on every network interface by default, so set `HOST=127.0.0.1` to keep it on your machine, and `PORT` to change the port.

The worker screens the CVs you submit. Each `--scope` is `TENANT:PODS:CLEARANCE`, and the worker only picks up CVs uploaded from a scope it was given, so the command lists one scope per demo Recruiter. If you leave one out, that account's CVs stay queued.

Both commands use the `just db` database unless you set `DATABASE_URL`.

### 4. Try it

1. Open http://127.0.0.1:8090/sign-in and pick a demo account, such as the Silico Recruiter in `pod_7p2m`.
2. Open **Intake**. It lists Sample CVs, each with what it demonstrates and the Band it should get.
3. Tick consent and press **Screen this CV** on one.
4. Open **Screening** to see the review once the worker has screened the CV.

Sign out to switch accounts. A sign-in lasts 8 hours. To see Tenant and Client Pod isolation, screen a CV as one Silico Recruiter, then sign in as the other: the CV is not there.

To try 07 Blind Scorecards, sign in as the Silico Recruiter in `pod_7p2m`. The seed approved one Shortlist for that account, so no worker is needed:

1. Open **Scorecards**, press **New Panel**, pick Candidate A, enter two Reviewer labels, one per line, and press **Create Panel**.
2. Copy each Reviewer link. The links show only on this first view.
3. Open each link in a private window. A Reviewer sees the guest-redacted CV and the Rubric, never another Reviewer's Scorecard. Rate each criterion, write a reason and press **Submit Scorecard**.
4. Back on the Panel, refresh. The last Scorecard reveals the Panel, or press **Close Panel early** to reveal it with the rest marked "did not submit".
5. Record a Hire or No-hire Debrief with a reason. A correction supersedes it, and both stay.
6. Open **Events** to see the `scorecards.*` events and the 07 figures.

To try the per-Tenant AI scoring switch, keep the worker running for both Tenants and use two tabs. An Admin and a Recruiter stay signed in side by side:

1. In one tab, sign in as the Silico Admin, open **Tenant** and press **Turn AI scoring off**. **Events** shows `tenancy.ai_scoring_switched` with `enabled: false`.
2. In the other tab, sign in as the Silico Recruiter in `pod_7p2m`. Intake and Screening say AI scoring is off. Screen a sample CV: within a second it goes to **Manual triage** with reason `ai_disabled`.
3. Sign out there and sign in as a Carbon Bank Recruiter. Screen a sample CV: it is scored as usual.
4. Back in the Admin tab, turn AI scoring on, open **Queue** and press **Retry** on the triaged job. It is scored, and **Events** shows `screening.job_retried`.

The sign-in keys live in the git-ignored `.keys/` folder, created on the first `just dev`. [The identity guide](docs/agents/identity.md) covers sign-in and tokens for scripts, and [the intake guide](docs/agents/intake.md#sample-cvs) covers the Sample CVs.

### 5. Optional: screen with a real model

By default the worker scores CVs with a built-in mock model, so results are the same on every run and cost nothing. For a live demo you can switch to a real model through [OpenRouter](https://openrouter.ai/):

1. Copy `.env.example` to `.env` and put your OpenRouter key in `OPENROUTER_API_KEY`. Git ignores `.env`.
2. In both terminals, load it with `set -a; . ./.env; set +a`, then restart `just dev` and `just worker`.

What changes with the key set:

- CVs at Confidentiality Tier 1 and 2 go to the real model. Tier 3 CVs stay on the mock and never leave your machine.
- The Intake page says the expected Bands are the mock's, since a real model may give a different Band.
- The worker stops calling OpenRouter once it has spent `OPENROUTER_SPEND_LIMIT_USD` (default $1.00, about 5,000 CVs) and sends every later CV to manual triage until you restart it.

To switch back, unset `OPENROUTER_API_KEY` and restart both. Use synthetic CVs only. [ADR 0006](docs/adr/0006-openrouter-for-demos.md) lists the guardrails and why.

Run `just ci` from a terminal without the key: with it, one live test makes a real call and spends from the key.

## Read next

- [AGENTS.md](AGENTS.md): how to work in this repo, for agents and the people directing them.
- [GLOSSARY.md](GLOSSARY.md): the domain terms.
- [docs/adr/](docs/adr/): architecture decisions.
- [docs/agents/](docs/agents/): a guide per module.
- [docs/deploy.md](docs/deploy.md): deploy the app and the worker to a Dokku host.
