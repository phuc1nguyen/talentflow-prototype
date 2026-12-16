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
just sync   # install the locked dependencies
just ci     # format check, lint and import contracts, strict type-check, tests
uv run talentflow   # serve the app on port 8090 (GET /health)
```

`just` with no arguments lists every recipe.

### Run the local coursework demo

Use Docker Desktop with the repository's Python, `uv` and `just` toolchain.

```sh
just sync
just db-up
source .keys/demo.env
just migrate
just seed-stage05
just demo
```

Open `http://127.0.0.1:8090/sign-in`. Use the `SI_RECRUITER` code from the ignored
`.keys/course-credentials.json` file and open **Sharing**. The picker shows approved guest-redacted
revisions for the signed-in Recruiter. `CB_T2` sees the separate Carbon Bank control. Each code
works once, and the actor session lasts 15 minutes. Restart `just demo` to generate new codes.
One listener per checkout holds the credentials file for that checkout. See
[the identity guide](docs/agents/identity.md) and [the Sharing guide](docs/agents/sharing.md).

Choose a separate name such as `just db-up replay-live` for an isolated database with its own
volume and loopback port. Source `.keys/demo.env` again after selecting a profile, or source
`.keys/demo-replay-live.env` to select it from another shell. `just seed-demo` prepares the base
Client Pods, Screening Requisitions and assigned Carbon Bank panel on a fresh profile.
The approved projection starts empty. Use
`just seed-stage05` for the initial approved fixtures, `just seed-stage05-replacement` to approve
the replacement fixture explicitly, or `just seed-stage05-carbon` for the standalone Carbon Bank
control. The database survives stops and restarts. `just db-reset replay-live` erases only that
named synthetic profile's container and data volume. Keep credentials files and signing keys
local. See [the local database script](scripts/local_demo_db.py).

For Stage 04, start with `just seed-demo` and `just demo`, which also runs the screening worker.
Upload a synthetic CV through **Intake**. The job status updates on its own until the job
finishes, then open **Screening** to review or approve. See the
[PDF and recruiter replay](docs/coursework/week3/evaluation-mock.md#four-page-cv-and-human-review-replay).

For the Carbon Bank panel, run `just seed-stage07` after migration and open **Scorecards** in the
course listener. Use separate browser profiles for `CB_REVIEWER_A`, `CB_REVIEWER_B` and
`CB_DEBRIEF`. Each reviewer submits both criterion ratings and reasons. When both submit, open
the panel results and record a debrief as `CB_DEBRIEF`. To rehearse the permissions check, also
run `just seed-stage05-carbon` and open that publication's Guest Review Link in a separate
profile. See [the Scorecards guide](docs/agents/scorecards.md) for test and replay details.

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
