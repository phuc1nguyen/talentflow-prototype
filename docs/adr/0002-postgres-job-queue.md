---
title: 0002. Queue background jobs in a Postgres table, not Redis
date: 2026-12-05
status: proposed (accepted when both owners approve the pull request that closes #11)
implements: course ADR-2026-001, uploads return 202 and scoring runs off the request thread; deviates from its Redis workers
tags: [adr, repo, intake, screening, adapters]
---

# 0002. Queue background jobs in a Postgres table, not Redis

## Context

Course ADR-2026-001 moves CV parsing and scoring off the request thread. An upload returns `202`
with a job ID, workers do the work, each queued job carries its tenant security context, and
idempotent job keys stop a retried upload from being billed twice. It names Redis workers for the
queue, following the data room: the AI safety rules require the enqueue step
(`05_tech_sandbox/sandbox/ai_kit/safety_and_fallback_rules.md`, GOV-AI-SAFE §1), the FinOps
breakdown counts retry waste that idempotent queue keys remove
(`05_tech_sandbox/5.3_devops_and_finops.md`, DOC-5.3 §5 and §6), and the architecture inventory
records that the existing Redis broker is not wired to the ATS
(`05_tech_sandbox/5.1_architecture_and_lineage.md`, DOC-5.1 §1.1).

This repo is a prototype, and its constraints differ from production:

- Postgres is already required. RLS, the Tenant data and every module's tables live there (ADR
  0001, #7).
- A Screening Run holds at most 150 CVs, and the demo runs a handful of runs, not the course's
  go-live load.
- Every service added to compose is one more thing `just ci`, the mock services (#8) and both teams'
  agents have to run and keep healthy.

## Decision

We will queue background jobs in a Postgres table behind a `JobQueue` port, instead of Redis.

- A worker claims the next job with `SELECT ... FOR UPDATE SKIP LOCKED`, so two workers never take
  the same job and neither waits on the other's lock.
- Enqueueing inserts a row in the same transaction as the work that creates it, such as storing an
  upload. The job exists if and only if that transaction commits.
- Each job has an idempotency key, unique within its Tenant. Enqueueing the same key twice returns
  the existing job.
- Each job row carries its Tenant context. The job table is a tenant table under RLS, and a worker
  sets the job's context with `SET LOCAL` before it reads anything else.
- Job ids use the `job_` prefix that telemetry's `RefKind` already reserves.
- `core` sees only the `JobQueue` port. The Postgres adapter lives in `adapters/postgres/`.

Built in #10, which is not done yet. #10 also settles the columns, where the port lives, and how a
worker learns that a job is waiting.

## Why

Enqueueing in the upload's own transaction removes a failure mode. With Redis, the database commit
and the enqueue are two writes: a crash between them loses a job or queues one for an upload that
never committed, and closing that gap needs an outbox table in Postgres anyway.

RLS covers the queue with no extra code. The course ADR requires each job to carry its security
context. In Postgres the job row is protected by the same policies as every other tenant table, and
a worker that forgets to set context sees no jobs at all.

Idempotency is a unique constraint, not application logic. The database rejects the duplicate.

The volume fits. Batches of at most 150 CVs are well within what row locking with `SKIP LOCKED`
handles on one Postgres, and the prototype adds no service to compose or CI.

The choice is cheap to reverse. Core sees only the port, so a Redis adapter can replace the Postgres
one without changing a module.

## Consequences

- This is a deviation from course ADR-2026-001. The course ADR stands for production; this repo
  does not claim a Postgres queue meets its go-live load.
- Workers find new jobs by polling or by `LISTEN`/`NOTIFY`. Either adds some latency between upload
  and the start of work, which matters little for a batch that takes seconds to score.
- Finished jobs accumulate. The table needs a retention rule or an index that keeps the claim query
  fast.
- A worker that holds a row lock for a whole job holds a database connection for that time. #10
  chooses between that and a lease column, under which a crashed worker's job is claimed again
  once its lease expires.
- Throughput is untested at the course ADR's go-live rate. Reopen this ADR if a load test at that
  rate shows the queue, not scoring, is the limit.

## Rules CI enforces

See the 2026-12-16 amendment for the tests #10 added. They cover: two workers never claim the same job, an enqueue with a known key
returns the existing job, and a worker without Tenant context sees no jobs.

## Alternatives considered

| Option | What it offers | Why not |
| :--- | :--- | :--- |
| Redis with Celery or ARQ workers, as course ADR-2026-001 names | The production design; high throughput | A second datastore in compose and CI; enqueue and commit are separate writes; RLS does not cover jobs |
| FastAPI background tasks in the API process | No queue at all | A restart loses in-flight jobs; no retry, no idempotency, no separate workers |
| A Postgres queue library such as procrastinate | Retries and scheduling built in | A dependency for what one table and one query cover; its tables would sit outside the module's own migrations and RLS |
| A managed cloud queue | Operated for us | The prototype has no cloud account, and tests would need a fake anyway |

## Amendment, 2026-12-16: a lease plus `SKIP LOCKED`

#10 chose a lease column over holding a row lock for the whole job. A worker claims in one short
transaction: `SELECT ... FOR UPDATE SKIP LOCKED` picks the oldest eligible job in its poll scope,
and the same transaction marks it running with a lease token, an attempt number and a 60-second
expiry. The row lock lasts only for that claim, so a second worker skips the row instead of
waiting, and no connection stays open while a CV is scored.

The lease covers what the row lock no longer does. A job whose lease expires is eligible again.
Completion is fenced: it commits only while the token, attempt and expiry still match. After
three expired attempts the job moves to manual triage.

The job is inserted in the same transaction as the upload, through the joint hand-off in
`adapters/postgres/screening_handoff/`. Each job references the upload that requested it, and
that foreign key is deferred, so a job without its upload cannot commit. Intake records the
returned job id on the upload as the receipt of its operation key, which is how a retried upload
returns the original job.

Tests: `tests/screening/test_queue.py` shows two workers claiming different jobs without waiting
on each other, a worker skipping a locked row, an expired lease being fenced and retried, and
a job without its upload being refused.
