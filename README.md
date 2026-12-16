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
`talentflow_app` role that the app connects as. The commands below use Docker, the repository's
`uv` and `just`, and synthetic data only.

```sh
docker run -d --name talentflow-db -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:55432:5432 postgres:16
docker exec -i talentflow-db psql -U postgres <<'SQL'
CREATE ROLE talentflow_owner LOGIN CREATEROLE PASSWORD 'owner';
CREATE DATABASE talentflow OWNER talentflow_owner;
SQL
MIGRATION_DATABASE_URL=postgresql://talentflow_owner:owner@127.0.0.1:55432/talentflow just migrate
docker exec -i talentflow-db psql -U talentflow_owner -d talentflow \
  -c "CREATE ROLE talentflow_local LOGIN PASSWORD 'local' IN ROLE talentflow_app"
```

Intake needs a Client Pod and a Requisition. Insert a synthetic one as the superuser:

```sh
docker exec -i talentflow-db psql -U postgres -d talentflow <<'SQL'
INSERT INTO client_pods (id, tenant_id, name) VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod');
INSERT INTO intake_requisitions (tenant_id, id, pod_id, title, policy_version, criteria)
VALUES ('ten_silico', 'req_2c7hn5q8', 'pod_7p2m', 'Case systems specialist', 'local-v1',
  '[{"key": "sql", "points": 25, "span": "SQL joins for case reconciliation"},
    {"key": "queue", "points": 35, "span": "async job queue"},
    {"key": "audit", "points": 25, "span": "audit trail reconciliation"},
    {"key": "continuity", "points": 15, "span": "Disaster-recovery rehearsal"}]');
SQL
```

Then serve the app and run the worker, each in its own shell:

```sh
export DATABASE_URL=postgresql://talentflow_local:local@127.0.0.1:55432/talentflow
just dev                                   # serves http://127.0.0.1:8090 (HOST and PORT override)
just worker --scope ten_silico:pod_7p2m:2  # TENANT:PODS:CLEARANCE, repeat --scope for more
```

Open `/sign-in`, pick a demo account, such as the Silico Recruiter in `pod_7p2m`, and open
**Intake** to upload a synthetic CV from `tests/screening/fixtures/`. The worker screens it, and
**Screening** shows the review. Sign out to pick another account. A sign-in lasts 8 hours, and the
account's actor id is what every audit column records. `just token` keeps the signing keys in the
ignored `.keys/` folder and still signs tokens for scripts, and `just dev` exports the matching
public keys and both signing keys. See [the identity guide](docs/agents/identity.md).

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
