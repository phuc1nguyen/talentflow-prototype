# TalentFlow prototype

The shared screening and sharing core of the TalentFlow ATS, serving two pilot Tenants, Carbon Bank and Silico, from one codebase. It is built on synthetic data only.

## Why it exists

Both pilots need the same fixes: tenant isolation that holds, CV scoring that reads every page off the request thread, and a way to show candidates to reviewers without exposing personal data. This repo builds those fixes once, as the baseline for three stages:

- **04 CV Screening** (Phuc): score a batch of CVs against a Requisition and route each Evaluation to human review.
- **05 Guest Shortlist Links & Native CV Anonymizer** (Slav): share a redacted Shortlist with a reviewer who has no account.
- **07 Blind Scorecards & Structured Client Rubrics** (Slav, after 05): reviewers score candidates against a rubric without seeing each other's scores.

The architecture follows a course decision (ADR-2026-001) whose evidence comes from a private course data room. Neither is in this repo; [docs/adr/](docs/adr/) restates what this repo adopts and where it deviates.

## Stack

Items marked with a ticket number are not on `main` yet.

- Python 3.14, [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/).
- FastAPI, with server-rendered Jinja2 and htmx pages (#27).
- SQLAlchemy Core, psycopg 3 and Alembic.
- Postgres 16 with row-level security on every tenant table, and a Postgres job queue instead of Redis (#10).
- Quality: ruff, strict pyright, import-linter, codespell and pytest; Postgres tests on testcontainers.

## Architecture at a glance

```text
adapters/  HTTP, Postgres, telemetry sinks        <- the edges
   |
core/      intake  screening  sharing  (07)       <- modules, never importing each other
           identity  tenancy  telemetry           <- shared kernel
   |
lib/       redaction                              <- imports nothing from the app
```

The core holds domain logic and ports and imports no framework or database driver; adapters implement the ports; `src/talentflow/__main__.py` wires them together. Import contracts in `pyproject.toml` fail CI when a dependency points the wrong way.

| Owner | Modules |
| :--- | :--- |
| Phuc ([@phuc1nguyen](https://github.com/phuc1nguyen)) | every module: intake, screening, redaction, sharing, scorecards, the shared kernel, migrations, CI, docs |

In the original plan ([map #1](https://github.com/phuc1nguyen/talentflow-prototype/issues/1)), Slav owned **05 Guest Shortlist Links & Native CV Anonymizer** and **07 Blind Scorecards & Structured Client Rubrics**, the sharing and scorecards modules, and co-owned the shared kernel with Phuc. Phuc now owns them.

## Run it locally

```sh
just sync   # install the locked dependencies and Playwright's Chromium
just ci     # format check, lint and import contracts, strict type-check, tests
```

`just` with no arguments lists every recipe. The tests drive the pages in headless Chromium to check
the layout. On Linux, Chromium needs system libraries: `uv run playwright install-deps chromium`
installs them with sudo.

### Run the app against a local database

The app needs Postgres 16, a schema owner that runs the migrations, and a login in the
`talentflow_app` role that the app connects as. These recipes need Docker, and use synthetic data
only:

```sh
just db         # start or reuse the talentflow-db container on 127.0.0.1:55432, with its logins
just migrate    # migrate it to the latest revision as the schema owner
just seed-demo  # the demo Client Pods and a Requisition for each demo account
```

Each one is safe to run again. `TALENTFLOW_DB_CONTAINER` and `TALENTFLOW_DB_PORT` run a second
container beside the first. Then serve the app and run the worker, each in its own shell:

```sh
just dev                                   # serves http://127.0.0.1:8090 (HOST and PORT override)
just worker --scope ten_silico:pod_7p2m:2 --scope ten_silico:pod_8v6n:2 \
  --scope ten_carbon_bank::3 --scope ten_carbon_bank::2
```

Both connect to `just db`'s database unless `DATABASE_URL` is set. Each `--scope` is
`TENANT:PODS:CLEARANCE`. A job is claimed only by a worker polling its uploader's exact scope, so
the command names one scope per demo Recruiter.

Open `/sign-in`, pick a demo account, such as the Silico Recruiter in `pod_7p2m`, and open
**Intake**. It lists Sample CVs, each with what it demonstrates and the Band it is expected to
get. Tick consent and press **Screen this CV** on one. The worker screens it, and **Screening**
shows the review. Sign out to pick another account. A sign-in lasts 8 hours, and the
account's actor id is what every audit column records. `just token` keeps the signing keys in the
ignored `.keys/` folder and still signs tokens for scripts, and `just dev` exports the matching
public keys and both signing keys. See [the identity guide](docs/agents/identity.md) and
[the intake guide](docs/agents/intake.md#sample-cvs).

### Screen with a real model through OpenRouter

The worker screens with the deterministic mock unless `OPENROUTER_API_KEY` is set. With the key, it
sends Candidates at Confidentiality Tier 1 and 2 to `OPENROUTER_MODEL` through OpenRouter, and keeps
Tier 3 on the in-process mock, so a Tier 3 CV never leaves the process. Use synthetic CVs only.
[ADR 0006](docs/adr/0006-openrouter-for-demos.md) says why and lists the guardrails.

To turn it on, copy `.env.example` to `.env`, put the key in it, and export it in both shells
before `just dev` and `just worker`:

```sh
set -a; . ./.env; set +a
```

The app reads the key only to tell Intake that the Expected Bands are the mock's. The worker stops
sending calls once the calls it made cost `OPENROUTER_SPEND_LIMIT_USD` (default $1.00), until it
restarts. To turn it off, unset `OPENROUTER_API_KEY` and restart both. CI never sets the key, and
the app tests ignore it. Run `just ci` from a shell without it: with the key exported,
`tests/screening/test_openrouter_live.py` makes one real call and spends from the key.

## Who reviews what

`main` takes squash merges only, after three checks pass: `quality` (`just ci`), `squash-message` (the PR title and one-line commits that become the squash commit) and `owner-review`.

`owner-review` waits for every [code owner](.github/CODEOWNERS) of a changed path except the author. A module's owner merges changes inside the module alone: its `core` or `lib` package and every folder named after it in `adapters/` and `tests/`. A change to shared files or another owner's module waits for that owner. Phuc is the only owner, so the check needs no review on his own PRs. `tests/test_conventions.py` fails when a file that imports a module sits outside that module's folders.

While the foundation is built, the repository variable `OWNER_REVIEW` set to `off` (Settings, Secrets and variables, Actions, Variables) makes `owner-review` pass with a notice; deleting it enforces review again. An open pull request is checked again only at its next push or review.

## Status

On `main`: the hexagonal skeleton with its import contracts and CI, branch protection with owner review, the PII-free telemetry schema, the redaction library, and row-level security with recruiter and guest token verification. The plan, open tickets and every settled decision are in [map #1](https://github.com/phuc1nguyen/talentflow-prototype/issues/1).

## Read next

- [AGENTS.md](AGENTS.md): how to work in this repo, for agents and the people directing them.
- [GLOSSARY.md](GLOSSARY.md): the domain terms.
- [docs/adr/](docs/adr/): architecture decisions.
- [docs/agents/](docs/agents/): a guide per module.
