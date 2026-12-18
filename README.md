# TalentFlow

AI-assisted CV screening that shows its evidence, built for a recruitment platform serving two very different clients from one codebase.

**Live demo: [talentflow.phuc1nguyen.com](https://talentflow.phuc1nguyen.com)**. Pick a demo account; there is nothing to sign up for.

![The Evaluation page: the CV as the model read it, after Redaction, beside each matched criterion quoted with a link to its page](docs/images/evaluation.png)

A fictional engagement: every company, person, CV and number in this repo is invented.

## The problem

TalentFlow is an applicant tracking system with two pilot clients, called Tenants here:

- **Carbon Bank** hires for itself. Its CVs carry Confidentiality Tiers, and executive-band Candidates must stay hidden from Recruiters without the Clearance for them.
- **Silico** is a staffing agency. Its Recruiters work in Client Pods for different end clients, and a Candidate placed under one pod's Exclusivity Lock must not leak to another.

The system they had failed both in the same ways:

- Tenant and tier scoping lived in an untyped column with row-level security off, so one bad query could show one client's Candidates to the other.
- AI scoring ran in the request thread on a CV cut at 4,096 characters, so the senior history on page 3 never counted, and an upload could time out.
- Personal data went to the model as is, and nothing stopped a CV from carrying hidden instructions to it.
- On the client's 30-case golden evaluation set, it passed 6.

Forking the product per client would double every fix. The brief was one shared core, with each client's differences behind seams.

## What it does

- **CV Screening.** A Recruiter submits a CV against a Requisition. A background worker reads every page, removes personal data, and asks the model for an Evaluation in which every matched criterion quotes the CV and names its page. A Band (strong, partial, low, insufficient) routes the Evaluation to a person; no code path rejects a Candidate.
- **Guest Shortlist Links.** A Recruiter shares an approved Shortlist with a client reviewer who has no account, through a signed link that expires in 72 hours and shows only redacted CVs.
- **Blind Scorecards.** A Panel of reviewers rates Candidates against a Rubric without seeing each other's scores until all have submitted or the Recruiter closes the Panel.
- **Admin.** Each Tenant's Admin can turn AI scoring off, which sends new CVs to manual triage, and retry jobs from the queue. An Admin sees ids and states, never a Candidate's CV.

<img src="docs/images/phone-evaluation.png" alt="The same Evaluation page on a phone, with the navigation folded into a menu" width="280" align="right">

## Decisions worth reading

Each links to the record of why, including what it cost.

- **One core, client differences behind ports** ([ADR 0001](docs/adr/0001-adopt-shared-talentflow-core.md)). Both Tenants run the same package; what differs between them, such as Silico's Client Pods, Carbon Bank's tiers and each Tenant's theme, is per-Tenant data or an adapter, never a fork. Import contracts fail CI when a module reaches into another.
- **Isolation in the database, not the query.** Every tenant table forces Postgres row-level security under a non-owner role, and the Tenant, Client Pods and Clearance come from the verified sign-in token. A query that forgets its context returns nothing, and a test proves it.
- **A Postgres job queue, not Redis** ([ADR 0002](docs/adr/0002-postgres-job-queue.md)). `SELECT ... FOR UPDATE SKIP LOCKED` gives two pilots a durable queue that shares the database's transactions and security context, with one less service to run.
- **Redaction before any model call** ([ADR 0006](docs/adr/0006-openrouter-for-demos.md)). Names, contacts, salary and identifiers are replaced before the text leaves; a CV with personal data left over is refused. Tier 3 CVs never leave the machine, and a spending cap stops the worker from calling the model past its budget.
- **Prompt-injection CVs go to a person.** The PDF reader finds text a reader cannot see (white, tiny, clipped, off-page) and sends that CV to manual triage before any model reads it.
- **Server-rendered pages** ([ADR 0004](docs/adr/0004-server-rendered-pages.md)). FastAPI, Jinja and htmx: a guest link renders one redacted Shortlist and ships no client app that could hold more.

## Results

The client's 30-case golden set runs in CI with a deterministic mock model, and was run twice by hand with a real model. [The full report](evals/golden/REPORT.md) lists every case with its reason.

| System | Pass | Fail | Not applicable |
| :--- | ---: | ---: | ---: |
| Old system | 6 | 24 | 0 |
| TalentFlow, mock model | 20 | 5 | 5 |
| TalentFlow, real model (17 CV cases, 2 runs) | 15 | 2 | |

The fails are kept visible, each with its cause: Redaction still lets health details and ethnicity reach the model ([#93](https://github.com/phuc1nguyen/talentflow-prototype/issues/93)), there is no score cache yet ([#94](https://github.com/phuc1nguyen/talentflow-prototype/issues/94)), and the real model sometimes returns no Evidence for a strong CV ([#95](https://github.com/phuc1nguyen/talentflow-prototype/issues/95)).

## Architecture at a glance

```text
adapters/  HTTP, Postgres, telemetry sinks        <- the edges
   |
core/      intake  screening  sharing  scorecards <- modules, never importing each other
           identity  tenancy  telemetry           <- shared kernel
   |
lib/       redaction                              <- imports nothing from the app
```

The core holds the domain logic and its ports, and imports no framework or database driver. Adapters implement the ports, and `src/talentflow/__main__.py` wires them together.

**Stack:** Python 3.14, FastAPI with Jinja2 and htmx, SQLAlchemy Core, psycopg 3, Alembic, Postgres 16. Quality gates: ruff, strict pyright, import-linter, codespell, pytest with testcontainers, and Playwright layout tests at desktop and phone sizes. Deployed with Dokku.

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

To try Blind Scorecards, sign in as the Silico Recruiter in `pod_7p2m`. The seed approved one Shortlist for that account, so no worker is needed:

1. Open **Scorecards**, press **New Panel**, pick Candidate A, enter two Reviewer labels, one per line, and press **Create Panel**.
2. Copy each Reviewer link. The links show only on this first view.
3. Open each link in a private window. A Reviewer sees the guest-redacted CV and the Rubric, never another Reviewer's Scorecard. Rate each criterion, write a reason and press **Submit Scorecard**.
4. Back on the Panel, refresh. The last Scorecard reveals the Panel, or press **Close Panel early** to reveal it with the rest marked "did not submit".
5. Record a Hire or No-hire Debrief with a reason. A correction supersedes it, and both stay.
6. Open **Events** to see the `scorecards.*` events and the Scorecards figures.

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

- The Intake page shows a **Score with the real model** checkbox beside the consent box, off by default. Tick it to send that Sample CV to the real model. Without the tick, the mock scores it as before.
- Only Sample CVs can use the real model. A CV posted to the upload route is always scored by the mock, so no unknown file reaches a third-party model.
- Tier 3 CVs stay on the mock and never leave your machine, ticked or not.
- Each visitor gets `REAL_MODEL_DAILY_PER_VISITOR` real-model runs per UTC day (default 5), and all visitors together get `REAL_MODEL_DAILY_TOTAL` (default 100). The checkbox shows how many are left. Once none are left, the mock scores the CV and the accepted page says why. A visitor is a keyed hash of the client address and the day, never the address itself. Set `VISITOR_HASH_KEY` to keep the counts across restarts of `just dev`; without it, each restart counts every visitor afresh.
- The Intake page says the expected Bands are the mock's, since a real model may give a different Band.
- As a final backstop, the worker stops calling OpenRouter once it has spent `OPENROUTER_SPEND_LIMIT_USD` (default $1.00, about 5,000 CVs) and sends every later CV to manual triage until you restart it.

To switch back, unset `OPENROUTER_API_KEY` and restart both. Use synthetic CVs only. [ADR 0006](docs/adr/0006-openrouter-for-demos.md) lists the guardrails and why.

Run `just ci` from a terminal without the key: with it, one live test makes a real call and spends from the key.

## Read next

- [AGENTS.md](AGENTS.md): how to work in this repo, for agents and the people directing them.
- [GLOSSARY.md](GLOSSARY.md): the domain terms.
- [docs/adr/](docs/adr/): architecture decisions.
- [docs/agents/](docs/agents/): a guide per module.
- [docs/deploy.md](docs/deploy.md): deploy the app and the worker to a Dokku host.

## Credits

Built by [Phuc Nguyen](https://github.com/phuc1nguyen). Slav designed Guest Shortlist Links and Blind Scorecards in the original plan and co-designed the shared kernel.

## License

[MIT](LICENSE).
