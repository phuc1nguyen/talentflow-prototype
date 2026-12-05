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
| Phuc ([@phuc1nguyen](https://github.com/phuc1nguyen)) | intake, screening, redaction |
| Slav ([@Slavster](https://github.com/Slavster)) | sharing, and the 07 module (#26) |
| Both | identity, tenancy, telemetry, migrations, CI, docs |

## Run it locally

```sh
just sync   # install the locked dependencies
just ci     # format check, lint and import contracts, strict type-check, tests
uv run talentflow   # serve the app on port 8090 (GET /health)
```

`just` with no arguments lists every recipe.

## Who reviews what

`main` takes squash merges only, after three checks pass: `quality` (`just ci`), `squash-message` (the PR title and one-line commits that become the squash commit) and `owner-review`.

`owner-review` waits for every [code owner](.github/CODEOWNERS) of a changed path except the author. A module's owner merges changes inside the module alone: its `core` or `lib` package and every folder named after it in `adapters/` and `tests/`. A change to joint files or the other owner's module waits for the other owner. `tests/test_conventions.py` fails when a file that imports a module sits outside that module's folders.

While the foundation is built, the repository variable `OWNER_REVIEW` set to `off` (Settings, Secrets and variables, Actions, Variables) makes `owner-review` pass with a notice; deleting it enforces review again. An open pull request is checked again only at its next push or review.

## Status

On `main`: the hexagonal skeleton with its import contracts and CI, branch protection with owner review, the PII-free telemetry schema, the redaction library, and row-level security with recruiter and guest token verification. The plan, open tickets and every settled decision are in [map #1](https://github.com/phuc1nguyen/talentflow-prototype/issues/1).

## Read next

- [AGENTS.md](AGENTS.md): how to work in this repo, for agents and the people directing them.
- [GLOSSARY.md](GLOSSARY.md): the domain terms.
- [docs/adr/](docs/adr/): architecture decisions.
- [docs/agents/](docs/agents/): a guide per module.
