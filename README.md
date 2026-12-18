# TalentFlow

AI-assisted CV screening that shows its evidence, built for a recruitment platform serving two different clients from one codebase.

**Live demo: [talentflow.phuc1nguyen.com](https://talentflow.phuc1nguyen.com)**. Pick a demo account. There is nothing to sign up for.

![The Evaluation page: the CV as the model read it, after Redaction, beside each matched criterion quoted with a link to its page](docs/images/evaluation.png)

This is a fictional engagement. Every company, person, CV and number in this repo is invented. [The case study](docs/case-study.md) covers the decisions, the trade-offs and what went wrong.

## The problem

TalentFlow is an applicant tracking system with two pilot clients, called Tenants here. **Carbon Bank** hires for itself and hides executive-band Candidates from Recruiters without the Clearance for them. **Silico** is a staffing agency whose Recruiters work in Client Pods, and a Candidate locked to one pod must not show up in another.

The old system failed both. Tenant scoping depended on every query remembering its filter. The model saw only the first 4,096 characters of a CV, along with the Candidate's personal data. It passed 6 of the client's 30 golden-set cases. Forking per client would double every fix, so the brief was one shared core.

## What it does

- **CV Screening.** A background worker reads every page, removes personal data, and asks the model to quote the CV for each criterion of the Requisition. A Band routes the Evaluation to a person. No code path rejects a Candidate.
- **Guest Shortlist Links.** A client reviewer with no account sees an approved Shortlist of redacted CVs through a link that expires in 72 hours.
- **Blind Scorecards.** Reviewers rate Candidates against a Rubric and see each other's scores only after all have submitted.
- **Admin.** Each Tenant's Admin can turn AI scoring off and retry jobs, and never sees a CV.

<img src="docs/images/phone-evaluation.png" alt="The same Evaluation page on a phone, with the navigation folded into a menu" width="280" align="right">

## Decisions worth reading

- **One core, client differences behind ports** ([ADR 0001](docs/adr/0001-adopt-shared-talentflow-core.md)). Import contracts fail CI when a module reaches into another.
- **Isolation in the database.** Every tenant table forces Postgres row-level security, scoped from the sign-in token. A query that forgets its scope returns nothing.
- **A Postgres job queue, not Redis** ([ADR 0002](docs/adr/0002-postgres-job-queue.md)). The job commits in the same transaction as the upload.
- **Redaction before any model call** ([ADR 0006](docs/adr/0006-openrouter-for-demos.md)). A CV with personal data left over is refused, and Tier 3 CVs never leave the server.
- **Hidden text goes to a person.** A CV with text a reader cannot see goes to manual triage before any model reads it.
- **Server-rendered pages** ([ADR 0004](docs/adr/0004-server-rendered-pages.md)). A guest link ships no client app that could hold more than one Shortlist.

## Results

The client's 30-case golden set runs in CI with a deterministic mock model. It was also run three times by hand with a real model. [The report](evals/golden/REPORT.md) gives a reason for every case.

| System | Pass | Fail | Not applicable |
| :--- | ---: | ---: | ---: |
| Old system | 6 | 24 | 0 |
| TalentFlow, mock model | 22 | 3 | 5 |
| TalentFlow, real model (17 CV cases, 3 runs) | 15 | 2 | |

Two mock fails need a score cache ([#94](https://github.com/phuc1nguyen/talentflow-prototype/issues/94)), and one needs offer approval, which is out of scope. The first two real runs failed on Redaction gaps, now closed ([#93](https://github.com/phuc1nguyen/talentflow-prototype/issues/93)). The third failed when the model returned no Evidence for three strong CVs ([#95](https://github.com/phuc1nguyen/talentflow-prototype/issues/95)).

## Architecture at a glance

```text
adapters/  HTTP, Postgres, telemetry sinks        <- the edges
   |
core/      intake  screening  sharing  scorecards <- modules, never importing each other
           identity  tenancy  telemetry           <- shared kernel
   |
lib/       redaction                              <- imports nothing from the app
```

Python 3.14, FastAPI, Jinja2 and htmx, SQLAlchemy Core, Postgres 16, deployed with Dokku. CI runs ruff, strict pyright, import-linter, pytest with testcontainers and Playwright layout tests.

## Run it locally

You need [uv](https://docs.astral.sh/uv/), [just](https://just.systems/) and Docker. Run `just` to list every recipe.

```sh
just sync && just db && just migrate && just seed-demo
HOST=127.0.0.1 just dev     # the app on port 8090, kept on this machine
just worker --scope ten_silico:pod_7p2m:2 --scope ten_silico:pod_8v6n:2 \
  --scope ten_carbon_bank::3 --scope ten_carbon_bank::2   # in a second terminal
```

Open `/sign-in`, pick a demo account, and screen a Sample CV from **Intake**. The worker scores CVs with a mock model unless `OPENROUTER_API_KEY` is set ([ADR 0006](docs/adr/0006-openrouter-for-demos.md)). `just ci` runs every check. Run it without that key, or one live test spends from it. `just eval` rewrites the golden-set report.

## Read next

- [docs/case-study.md](docs/case-study.md): the engagement, decisions and lessons, in one read.
- [AGENTS.md](AGENTS.md): how to work in this repo, for agents and the people directing them.
- [GLOSSARY.md](GLOSSARY.md): the domain terms.
- [docs/adr/](docs/adr/): architecture decisions.
- [docs/agents/](docs/agents/): a guide per module.
- [docs/deploy.md](docs/deploy.md): deploy the app and the worker to a Dokku host.

## Credits

Built by [Phuc Nguyen](https://github.com/phuc1nguyen). Slav designed Guest Shortlist Links and Blind Scorecards in the original plan and co-designed the shared kernel.

## License

[MIT](LICENSE).
