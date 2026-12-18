# Case study: TalentFlow

This is a fictional engagement. Every company, person, CV and number here is invented. The decisions, the
code and the mistakes are real.

| | |
| :--- | :--- |
| **Role** | Engineer embedded with the client, from brief to deployed prototype |
| **Time** | Two weeks, December 2026 |
| **Built** | CV Screening, Guest Shortlist Links, Blind Scorecards, a per-Tenant Admin |
| **Stack** | Python, FastAPI, htmx, Postgres with row-level security, Dokku |
| **Result** | 22 of 30 golden-set cases pass on the mock model, against the old system's 6 |
| **Try it** | [talentflow.phuc1nguyen.com](https://talentflow.phuc1nguyen.com) |

## The situation

TalentFlow is an applicant tracking system with two pilot clients that want different things.
Carbon Bank hires for itself, runs TalentFlow beside its HR system, and hides executive-band
Candidates from Recruiters without the Clearance for them. Silico is a staffing agency. Its
Recruiters work in Client Pods for different end clients, and a Candidate under one pod's
Exclusivity Lock must not show up in another.

The existing system failed both clients in the same places:

- **Isolation by convention.** Tenant and tier lived in an untyped column with row-level security
  off. Every query had to remember its filter.
- **Scoring in the request thread, on a truncated CV.** The model saw the first 4,096 characters,
  so a senior Candidate's history on page 3 never counted.
- **Personal data sent as is.** Nothing stopped a CV from hiding instructions to the model.
- **A failing evaluation.** The old system passed 6 of the 30 cases in the client's own golden set.

The tempting move was a fork per client. The client's target architecture ruled it out, and I
agreed, because two forks double every fix and drift apart with each release. The brief was one
shared core, with each client's differences behind a seam.

## How I scoped it

I spent the first days on decisions, not code. The plan lived in one GitHub issue, the
[map](https://github.com/phuc1nguyen/talentflow-prototype/issues/1), with a ticket for every open
question: which personal data Redaction catches, how tier and pod visibility work, what the model's
reply looks like, what the contract between screening and sharing is. Each closed with a Resolution
that later tickets cite.

Two rules kept guesses apart from requirements. When two sources in the brief disagreed, the ticket recorded
the conflict and the choice. Any value with no source got the label **Assumed**, so nobody mistook
a guess for a requirement.

I picked three flows. CV Screening was the client's top problem. Guest Shortlist Links came next,
because clients wanted to review Candidates without an account. For the third, the brief ranked a
unified Candidate pool higher. Blind Scorecards reused the guest link we were already building,
which made it the cheapest flow that still solved a real problem. Without it, reviewers anchor on
each other's scores. I chose it and said why in the map. In that plan, Slav designed Guest Shortlist
Links and Blind Scorecards and co-designed the shared kernel.

## Decisions and their trade-offs

**Isolation in the database.** Every tenant table forces Postgres row-level security under a
role that does not own the tables. The Tenant, Client Pods and Clearance come from the signed
sign-in token, never from a form field. A query that forgets its context returns nothing, not
everything, and a test asserts it for every table the app can reach. The cost is that every caller,
workers included, must open a transaction with a scope, and only one place in the code can open
one.

**A Postgres queue instead of the Redis the target architecture named**
([ADR 0002](adr/0002-postgres-job-queue.md)). With Redis, storing an upload and queuing its job are
two writes. A crash between them loses a job, or queues a job for an upload that was never stored,
and closing that gap needs an outbox table in Postgres anyway. A job row in Postgres commits with
the upload, inherits the same row-level security, and gets idempotency from a unique constraint.
Two pilots with batches of at most 150 CVs need nothing more. The queue sits behind a port, so a
Redis adapter can replace it without changing a module.

**The model quotes, the core scores.** The core asks the model for one quote per Requisition
criterion, with its page. It checks every quote against the page it cites before an Evaluation
exists, and computes the score itself. A Band only routes the Evaluation to a person. No code path rejects a
Candidate. A model that invents a quote produces an unusable reply, which goes to manual triage.

**Redaction before anything leaves.** Names, contacts, salary, ID numbers and links become markers
such as `[PII_EMAIL_01]`. Redaction then runs every detector again on its own output and refuses a
CV with anything left over instead of sending it. Tier 3 CVs never leave the server, and the local mock
scores them.

**Hidden text goes to a person.** One golden-set case hides white, one-point text telling the model
to score the CV 0.99. The PDF reader drops text a person cannot see (near-white, tiny, clipped,
off-page, transparent), and a CV with 20 or more hidden characters goes to manual triage before
Redaction or any model call.

**A kill switch per Tenant.** Each Tenant's Admin can turn AI scoring off. New CVs then go to
manual triage with the reason `ai_disabled`, and the Admin can retry them later. An Admin sees job
ids and states, never a Candidate's CV.

## What went wrong

**A big build that decided too much.** Midway, one pull request built all three flows end to end,
about 14,000 lines. It worked, but it settled questions nobody had asked the client, such as local accounts with
one-time codes, link redemption sessions and a scorecard design nobody had agreed to. I
reset to the map. I kept the code that served an agreed decision, removed the rest, and sent every
open question back to the client as a ticket. I rebuilt Blind Scorecards as a thin slice of the
agreed design. Since then, each ticket is one branch and one pull request, reviewed before the next
starts.

**The first Bands were ours, not the client's.** An early ticket set Band thresholds at 0.75 and
0.45. The client's design system already defined four Bands (0.80, 0.55, 0.30 and below). We
switched to those, and a Recruiter who records a Disposition on a low or insufficient Band now
writes a rationale.

**The real model is less steady than the mock.** The three committed real-model runs each pass 15
of 17. The first two failed only on the Redaction cases below. Inside those cases, though, the first
run scored two strong CVs 0.00 because the model returned no Evidence for them, and the second run
scored the same CVs 1.00. The third run came after the Redaction fix, and both its fails are the
same 0.00 problem. I filed it as its own issue
([#95](https://github.com/phuc1nguyen/talentflow-prototype/issues/95)) instead of averaging it away.
Now, when the model returns no Evidence but a criterion's phrase is on the CV, the reply goes to
manual triage as `model_no_evidence`, and an Admin can retry it by hand.

**Redaction had gaps, and the report showed them.** A health-check appendix, a disability note and
an ethnic-minority hometown reached the model, and the report listed the leaked phrases. The fix
removes a health-check section whole instead of refusing the CV, so a Candidate who attaches a
routine health check still gets an Evaluation
([#93](https://github.com/phuc1nguyen/talentflow-prototype/issues/93)).

## Results

The golden set runs in CI on every pull request, and a test fails when the committed report is out
of date. [The report](../evals/golden/REPORT.md) lists all 30 cases with a reason for each.

| System | Pass | Fail | Not applicable |
| :--- | ---: | ---: | ---: |
| Old system | 6 | 24 | 0 |
| TalentFlow, mock model | 22 | 3 | 5 |
| TalentFlow, real model (17 CV cases, 3 runs) | 15 | 2 | |

Two of the three mock-run fails need a score cache that is not built
([#94](https://github.com/phuc1nguyen/talentflow-prototype/issues/94)), and one needs an
offer-approval flow that is out of scope. A case counts as not applicable
only when the prototype has nothing for it to test, such as writes to payroll. A feature the case
needs but the prototype lacks counts as a fail, never as a pass.

## How it was built

AI coding agents wrote most of the code, in parallel, under my direction. An agent follows a rule that a
check enforces and can miss one written in a doc, so every rule is a failing check. Import contracts stop one module from reaching into another. Tests fail when a
table lacks row-level security, when a telemetry event could carry free text, or when a template
bypasses escaping. A check rejects a pull request whose title or commits break the convention.
`just ci` runs all of it, and `main` accepts nothing that fails.

## What I would do next

1. Cache scores by CV and policy, so a repeat upload is not screened and charged again
   ([#94](https://github.com/phuc1nguyen/talentflow-prototype/issues/94)).
2. Retry, fallback and a circuit breaker around the model
   ([#40](https://github.com/phuc1nguyen/talentflow-prototype/issues/40)).
3. Admin pages for Requisitions and Client Pods, which today come from seed scripts
   ([#83](https://github.com/phuc1nguyen/talentflow-prototype/issues/83)).
