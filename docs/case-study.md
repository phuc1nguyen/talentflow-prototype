# Case study: TalentFlow

A fictional engagement: every company, person, CV and number here is invented. The decisions, the
code and the mistakes are real.

| | |
| :--- | :--- |
| **Role** | Engineer embedded with the client, from brief to deployed prototype |
| **Time** | Two weeks, December 2026 |
| **Built** | CV Screening, Guest Shortlist Links, Blind Scorecards, a per-Tenant Admin |
| **Stack** | Python, FastAPI, htmx, Postgres with row-level security, Dokku |
| **Result** | 20 of 30 golden-set cases pass on the mock model, against the old system's 6 |
| **Try it** | [talentflow.phuc1nguyen.com](https://talentflow.phuc1nguyen.com) |

## The situation

TalentFlow is an applicant tracking system with two pilot clients that want different things.
Carbon Bank hires for itself, runs TalentFlow beside its HR system, and hides executive-band
Candidates from Recruiters without the Clearance for them. Silico is a staffing agency: its
Recruiters work in Client Pods for different end clients, and a Candidate under one pod's
Exclusivity Lock must not show up in another.

The existing system failed both clients in the same places:

- **Isolation by convention.** Tenant and tier lived in an untyped column with row-level security
  off. Every query had to remember its filter.
- **Scoring in the request thread, on a truncated CV.** The model saw the first 4,096 characters,
  so a senior Candidate's history on page 3 never counted.
- **Personal data sent as is,** and nothing stopping a CV from hiding instructions to the model.
- **6 of 30** on the client's own golden evaluation set.

The tempting move was a fork per client. The client's target architecture ruled it out, and I
agreed: two forks double every fix and drift apart with each release. The brief was one shared
core, with each client's differences behind a seam.

## How I scoped it

I spent the first days on decisions, not code. The plan lived in one GitHub issue, the
[map](https://github.com/phuc1nguyen/talentflow-prototype/issues/1), with a ticket for every open
question: which personal data Redaction catches, how tier and pod visibility work, what the model's
reply looks like, what the contract between screening and sharing is. Each closed with a Resolution
that later tickets cite.

Two rules kept the research honest. When two sources in the brief disagreed, the ticket recorded
the conflict and the choice. A value with no source was labeled **Assumed**, so nobody mistook a
guess for a requirement.

Three flows made the cut. CV Screening was the client's top pain. Guest Shortlist Links came next:
clients wanted to review Candidates without an account. For the third, the brief ranked a unified
Candidate pool higher, but Blind Scorecards reused the guest link we were already building, so it
was the cheapest flow that still solved a real problem: reviewers anchoring on each other's
scores. I chose it and said why in the map.

## Decisions and their trade-offs

**Isolation in the database.** Every tenant table forces Postgres row-level security under a
role that does not own the tables. The Tenant, Client Pods and Clearance come from the signed
sign-in token, never from a form field. A query that forgets its context returns nothing, not
everything, and a test asserts it for every table the app can reach. The cost: every caller,
workers included, must open a transaction with a scope, and there is exactly one place in the code
that can.

**A Postgres queue instead of the Redis the target architecture named**
([ADR 0002](adr/0002-postgres-job-queue.md)). This was a deliberate deviation. With Redis, storing
an upload and queuing its job are two writes, and a crash between them loses a job or queues a
ghost; closing that gap needs an outbox table in Postgres anyway. A job row in Postgres commits
with the upload, inherits the same row-level security, and gets idempotency from a unique
constraint. Two pilots with batches of at most 150 CVs fit comfortably. The queue sits behind a
port, so Redis can come back without touching a module.

**The model quotes; the core scores.** The model is asked for one quote per Requisition criterion,
with its page. The core checks every quote against the page it cites before an Evaluation exists,
and computes the score itself. A Band only routes the Evaluation to a person; no code path rejects a
Candidate. A model that invents a quote produces an unusable reply, which goes to manual triage.

**Redaction before anything leaves.** Names, contacts, salary, ID numbers and links become markers
such as `[PII_EMAIL_01]`. Redaction then runs every detector again on its own output, and a CV with
anything left over is refused instead of sent. Tier 3 CVs never leave the server at all; they are
scored by the local mock.

**Hidden text goes to a person.** One golden-set case hides white, one-point text telling the model
to score the CV 0.99. The PDF reader drops text a reader cannot see (near-white, tiny, clipped,
off-page, transparent), and a CV with 20 or more hidden characters goes to manual triage before
Redaction or any model call.

**A kill switch per Tenant.** Each Tenant's Admin can turn AI scoring off. New CVs then go to
manual triage with the reason `ai_disabled`, and the Admin can retry them later. An Admin sees job
ids and states, never a Candidate's CV.

## What went wrong

**A big build that decided too much.** Midway, one pull request built all three flows end to end:
about 14,000 lines. It worked, but it had settled questions the client had never been asked: local
accounts with one-time codes, link redemption sessions, a scorecard design nobody had agreed to. I
reset to the map. Code that served an agreed decision stayed, the rest was removed, and every open
question went back to the client as a ticket. Blind Scorecards was rebuilt as a thin slice from the
agreed design. Since then, each ticket is one branch and one pull request, reviewed before the next
starts.

**The first Bands were ours, not the client's.** An early ticket set Band thresholds at 0.75 and
0.45. The client's design system already defined four Bands (0.80, 0.55, 0.30 and below). We
switched to those, and a Recruiter who records a Disposition on a low or insufficient Band now
writes a rationale.

**The real model is less steady than the mock.** The two committed real-model runs each pass 15 of
17, failing only the two Redaction cases below. But across runs, the model sometimes returned no
Evidence at all for a strong CV, which scores 0.00, and which case it hit changed from run to run.
That is its own issue ([#95](https://github.com/phuc1nguyen/talentflow-prototype/issues/95))
instead of being averaged away.

**Redaction has gaps, and the report says so.** A health-check appendix and an ethnic-minority
hometown reach the model. Both fail in the report, with the leaked phrases listed
([#93](https://github.com/phuc1nguyen/talentflow-prototype/issues/93)).

## Results

The golden set runs in CI on every pull request, so the report cannot go stale.
[The report](../evals/golden/REPORT.md) lists all 30 cases with a reason for each.

| System | Pass | Fail | Not applicable |
| :--- | ---: | ---: | ---: |
| Old system | 6 | 24 | 0 |
| TalentFlow, mock model | 20 | 5 | 5 |
| TalentFlow, real model (17 CV cases, 2 runs) | 15 | 2 | |

The five mock-run fails: two need a score cache that is not built
([#94](https://github.com/phuc1nguyen/talentflow-prototype/issues/94)), two are the Redaction gaps
above, and one needs an offer-approval flow that is out of scope. A case for a feature the
prototype does not have counts as not applicable, never as a pass.

## How it was built

Most of the code was written by AI coding agents, in parallel, directed by me. That changed how
rules had to work: an agent follows a rule it is checked against, not one written in a doc. So the
rules are failing checks. Import contracts stop one module from reaching into another. Tests fail
when a table lacks row-level security, when a telemetry event could carry free text, or when a
template bypasses escaping. A check rejects a pull request whose title or commits break the
convention. `just ci` runs all of it, and `main` accepts nothing that fails.

## What I would do next

1. Close the Redaction gaps for health, disability and ethnicity (#93).
2. Make the real model's empty replies retry once before triage (#95), and cache scores by CV and
   policy (#94).
3. Retry, fallback and a circuit breaker around the model
   ([#40](https://github.com/phuc1nguyen/talentflow-prototype/issues/40)).
4. Admin pages for Requisitions and Client Pods, which today come from seed scripts
   ([#83](https://github.com/phuc1nguyen/talentflow-prototype/issues/83)).
