# AGENTS.md

The entry point for every agent working in this repo.
`CLAUDE.md` is a symlink to this file.

## What this repo is

The prototype of the shared TalentFlow core for three stages: **04 CV Screening** (Phuc),
**05 Guest Shortlist Links & Native CV Anonymizer** (Slav) and **07 Blind Scorecards & Structured
Client Rubrics** (Slav, after 05). Both pilot Tenants, Carbon Bank and Silico, run on one codebase.

The repo is **public** and uses **synthetic data only**: invented names, numbers and CVs. Course
material stays out of it: the data room, the Session 6 handout, real names and secrets are never
committed, pasted into a file, issue or PR, or quoted. Cite them by path and doc id instead (see
[The data room](#the-data-room)).

## Start

```sh
just sync   # install the locked dependencies into .venv
just ci     # the gate CI runs; run it before every push
```

`just ci` runs `fmt-check` (ruff format), `lint` (ruff, `lint-imports` for the import contracts,
codespell for American spelling), `check` (strict pyright) and `test` (pytest). `just fmt` fixes
formatting, `just` lists every recipe, and `just dev` serves the app on port 8090 against the
local database `just db`, `just migrate` and `just seed-demo` set up
([the README](README.md#run-it-locally)).

## Layout

```
src/talentflow/
  core/       domain logic and ports; one package per module
  lib/        libraries the core may import, which import nothing back (lib/redaction)
  adapters/   HTTP, Postgres and other edges, one folder per module inside each
  config.py   settings read from the environment
  __main__.py the composition root: the only place adapters are wired to the core
```

The import contracts in `pyproject.toml` fail `just lint` when a dependency points the wrong way:

- `core` imports no adapter, config, composition root, web framework or database driver. Put that
  code in an adapter behind a port.
- `intake`, `screening` and `sharing` never import each other. They may import the shared kernel
  and `lib`. Inside the kernel, `identity` imports `tenancy`, which imports `telemetry`. A new core
  package must be added to a layer.
- `intake` and `screening`, core and adapters, never import each other, even indirectly. Only
  `adapters/postgres/screening_handoff/` composes them.
- `sharing` and `scorecards`, core and adapters, never import `screening` or `intake`, even
  indirectly. Only `adapters/postgres/shortlists/approval.py` composes them.
- `sharing` and `scorecards` adapters never import each other's module, core or adapters, even
  indirectly. Only `adapters/postgres/panel_sources/` composes them.
- `lib` imports nothing from the app. Adapters never import `config` or `__main__`.

[ADR 0001](docs/adr/0001-adopt-shared-talentflow-core.md) says why.

## Who owns what

| Owner | Modules |
| :--- | :--- |
| Phuc (`@phuc1nguyen`) | every module: `core/intake`, `core/screening`, `lib/redaction`, `core/sharing`, `core/scorecards`, `core/identity`, `core/tenancy`, `core/telemetry`, migrations, CI, `pyproject.toml`, the glossary, ADRs, this file |

In the original plan (map #1), Slav owned 05 Guest Shortlist Links and 07 Blind Scorecards, the
`core/sharing` and `core/scorecards` modules, and co-owned the shared kernel with Phuc. Keep that
credit wherever the plan is described. Phuc now owns every module: assign issues, request reviews
and route every decision to Phuc only.

A module owns its `core` or `lib` package plus every `adapters/**/<module>/` folder,
`tests/<module>/` and `docs/agents/<module>.md`. [`.github/CODEOWNERS`](.github/CODEOWNERS) is the
source of truth. Two checks enforce it:

- `tests/test_conventions.py` fails when a module has no CODEOWNERS lines for its folders, when a
  file that imports a module sits outside that module's folders, or when another module imports a
  module's `tables.py`.
- The `owner-review` check waits for every code owner of a changed path except the author. A change
  inside your own module needs no other review; a change to shared files or another owner's module
  waits for that owner. Phuc is the only owner, so his own PRs need no other review. While the
  foundation is built, the repository variable `OWNER_REVIEW=off` (Settings, Secrets and
  variables, Actions, Variables) makes the check pass with a notice; deleting the variable enforces
  review again. An open PR is checked again only at its next push or review.

## Workflow: one ticket, one branch, one PR

1. Take one ticket from [map #1](https://github.com/phuc1nguyen/talentflow-prototype/issues/1).
2. Branch from `main` as `<scope>/<issue>-<slug>`, for example `screening/10-intake-upload`.
3. Commit in **one line each, with no body**, and no `Co-Authored-By` or "Generated with" line.
4. Open one PR titled `type(scope): subject`. The scope is the module the change is in, or `repo`.
   Fill every section of [the template](.github/pull_request_template.md), with `Closes #<issue>`.
   Write each paragraph and bullet on one line; GitHub renders hard wraps as line breaks.
5. The PR squash-merges once `quality`, `squash-message` and `owner-review` pass. `main` takes no
   direct push and no force-push.

The squash commit is the PR title followed by the branch's commit lines, so detail belongs in the
PR description. The `squash-message` check (`scripts/check_pr.py`) fails a title outside the
convention, an unknown type or scope, a commit with a body, and an attribution line.

## Where decisions live

- **Map #1**: the destination, the Notes (settled rules) and "Decisions so far", one line per
  closed ticket. Read it before starting a ticket.
- **Ticket resolutions**: a closed ticket's Resolution comment lists the facts later tickets depend
  on. Follow the links from the map.
- **ADRs** in [`docs/adr/`](docs/adr/): why the architecture is the way it is. They cite course
  ADR-2026-001; it never cites them.
- **[ADR 0003](docs/adr/0003-module-contracts.md)**: the contract between each pair of modules
  and the one joint adapter allowed to know both sides.
- **[GLOSSARY.md](GLOSSARY.md)**: the domain terms. Use them in code, docs, issues and PRs, and
  never the words listed under _Avoid_ (Evaluation, not score; Requisition, not JD).
- **Module guides** in [`docs/agents/`](docs/agents/): read the guide for any module you touch
  before changing it.

## The data room

Every decision that needs Phuc's judgment rests on evidence from the Pragmati data room:
grilling and prototype tickets, ADRs, ticket resolutions and fixture values.

- **Cite** the file path within the data room and the doc id where one exists, for example
  `05_tech_sandbox/5.4_security_compliance_nfrs.md` (DOC-5.4 §2.2) or GOV-AI-SAFE §2.
- **When sources conflict**, record the conflict and the choice made, as the fixture research (#4)
  and the tier ticket (#12) did.
- **A value with no source** is labeled **Assumed**.
- The Session 6 handout is the source of truth for flows and numbers.

The data room is course material and is never committed. Each person keeps a local copy outside
the repo, expected beside the checkout at `../pragmati/pragmati_data_room/`, with the folders
`00_exec_brief`, `01_commercial`, `02_org_ops`, `03_product_gov`, `04_customer_evidence` and
`05_tech_sandbox`. If it is not there, ask your human for the path. Read it in place; cite it, never
copy, fetch or quote it into the repo.

## Definition of done

- `just ci` passes locally, and `quality`, `squash-message` and `owner-review` pass on the PR.
- New behavior has tests on synthetic data, in `tests/<module>/` for a module's code.
- The module's guide in `docs/agents/` matches what changed, and new domain terms are in the
  glossary.
- A decision the PR settles is recorded where the next agent will look: a Resolution comment on the
  ticket, a line under "Decisions so far" in map #1, and an ADR when the architecture changes.
