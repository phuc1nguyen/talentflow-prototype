---
title: 0001. One shared TalentFlow core for both clients
date: 2026-12-05
status: proposed (accepted when both owners approve the pull request that closes #11)
implements: the target architecture, one shared core with client seams, RLS, async scoring and no autonomous rejection
tags: [adr, repo, tenancy, screening, sharing]
---

# 0001. One shared TalentFlow core for both clients

## Context

TalentFlow must serve two pilot Tenants, Carbon Bank and Silico. Carbon Bank runs integrated and
Silico runs standalone. The legacy system made three choices that this core replaces: an ATS
hard-wired to Core HCM, tenant and tier scoping kept in an untyped column with RLS off, and AI
scoring run in the request thread on a truncated CV. This ADR states the target architecture. This
repo builds the prototype of that core for stages 04, 05 and 07.

Three facts shape how the target architecture applies here:

- The repo is a prototype on synthetic data. It has no legacy schema to migrate, no production
  traffic and no production AI provider, so a migration plan, kill switches and a FinOps guard
  have nothing to act on yet.
- Two owners build in parallel, each with their own agents. A rule that is not a failing check does
  not hold.
- The requirements come from the client brief, which is private and not in the repo: its security
  and NFR baseline, its AI safety rules and its architecture lineage. This ADR restates them and
  adds no requirement of its own.

## Decision

One codebase, the `talentflow` package, serves both Tenants. Client differences live behind ports in
`core`, and each client's behavior is an adapter or per-Tenant data, never a fork. Each requirement
applies as follows.

| Requirement | How this repo applies it | Status |
| :--- | :--- | :--- |
| One shared core, no fork per client | One package for both Tenants. `core` holds domain logic and ports; `adapters` hold HTTP, Postgres and other edges; `__main__.py` is the only composition root | On `main` (#5) |
| Client differences sit behind seams | Ports in `core`, adapters at the edge. The repo is stricter than the requirement: `core` imports no framework or database driver, so every edge is a port, not only the three client seams | On `main` (#5) |
| Org and budget check, hire and shortlist events | Bench ERP and VN-PaySync run as documented simulators but stay unwired. Stages 01, 02, 06, 08 and 09 are out of scope | Simulators in #8 |
| Inference seam with redaction before egress | `lib/redaction` removes personal data with the `model` profile before text reaches the AI model, and refuses a CV when personal data remains. The AI model is a mock whose chaos settings exercise the BM25 fallback | Redaction on `main` (#13, #28); mock model in #3 and #8 |
| Tenant, tier and pod as typed columns under `ENABLE` + `FORCE ROW LEVEL SECURITY`, with `SET LOCAL` context on every transaction | RLS from the first migration on every tenant table, a non-owner app role, and a test that a query without context returns nothing. Confidentiality Tier is a number 1 to 3 on the Candidate, checked against the clearance on the recruiter token | On `main` (#7) |
| Tenant mode comes from the server, never from the request | Two Tenants, `ten_carbon_bank` (integrated) and `ten_silico` (standalone). The Tenant, Client Pods and clearance come from the verified token, never from a request field | On `main` (#7) |
| A Candidate can sit in several Silico Client Pods, with exclusivity locks | Silico Candidates are visible tenant-wide; notes and searches stay in the pod; a minimal lock table hides a locked Candidate's details from other pods | Lock table and policy pattern on `main` (#7); Candidate tables in #10 |
| Guest review links use a signed token of at most 72 h with redacted scope | One auth adapter with two token kinds. A guest token has its own audience and grants one Shortlist. Guests see `guest`-redacted text only, which also removes employer names | Redaction on `main` (#28); tokens on `main` (#7); Shortlist contract in #2; pages in ADR 0004 (PR #30) |
| Uploads return `202` with a job ID; scoring runs in the background | Intake returns `202` with a job id, and workers take jobs from a queue keyed by an idempotency key. The queue is a Postgres table, not Redis: see [ADR 0002](0002-postgres-job-queue.md) | #10 |
| Each queued job carries its security context | A job row carries its Tenant context, and the worker sets it with `SET LOCAL` before it reads anything | ADR 0002; built in #10 |
| CVs are read in full, then redacted, then scored | Redaction takes every page. Fixture CVs run 4 to 9 pages, with senior history past the old 4,096-character cut | Redaction on `main` (#28); fixtures in #9 |
| Ingest refuses a CV without `pdpa_consent_ts` | Intake refuses the CV | #10 |
| Tenant-scoped extraction cache | Candidates are de-duplicated per Tenant by the CV's sha256 | #10 |
| No autonomous rejection | A Band (`strong`, `partial`, `low`, `insufficient`) only routes an Evaluation to human review. Only a recruiter records a Disposition; no code path rejects a candidate on a score | `Band` on `main` (#5); applies when screening records Dispositions (stage 04) |

Not adopted in this baseline: the expand-and-contract migration (there is no legacy schema), the kill
switches, the per-Tenant AI allowance, the top-12 frontier routing, the score
cache, erasure within 72 h, SAML or OIDC, and the hash-chained audit table. Each needs a production
dependency the prototype does not have. A ticket adds one when a stage needs it.

## Why

The client needs two pilots on one codebase. A fork per client doubles every fix, and the two forks
drift apart with each release. Seams keep each client's difference in one adapter or in per-Tenant
data, so a fix in the shared core reaches both Tenants at once.

Each other point fixes one legacy failure. RLS in the database keeps one Tenant's rows from the
other even when a query forgets a filter. Scoring off the request thread keeps an upload fast, and
reading the full CV stops senior history past the old cut from being lost. Scores only route work to
a person, so no candidate is rejected by a model alone.

The repo goes further on layering because of who writes the code. The target architecture puts
ports only at the three client seams, since a port with one implementation swaps nothing in
production. Here a port has a second user even without a second vendor: the in-memory adapter tests run against, as
`EventSink` has `MemorySink`. The import contracts are what keep two teams' agents from coupling
modules by accident. The cost is a few small interfaces.

## Consequences

- A change that needs a framework or database inside `core` fails `just lint`. It belongs in an
  adapter behind a port.
- Every tenant table needs RLS policies in its migration, and every caller, including workers, must
  set context first. A query without context returns nothing instead of everything.
- Sharing never receives unredacted personal data and never imports `lib/redaction`. It gets
  `guest`-redacted pages through the Shortlist port (#2).
- Features the target architecture includes but this baseline leaves out stay out until a ticket on map #1
  adds them. A pull request that adds one without a ticket is out of scope.

## Rules CI enforces

| Rule | Check |
| :--- | :--- |
| `core` imports no adapter, config, composition root, framework or database driver | import contract `core depends on nothing at the edges` (`just lint`) |
| `intake`, `screening` and `sharing` import only the shared kernel below them, never each other | import contract `core modules layer on the shared kernel` |
| `lib` imports nothing from the app | import contract `lib imports nothing from the app` |
| Adapters never reach the composition root | import contract `adapters never reach the composition root` |
| A module's tables are imported only by that module | `test_a_modules_tables_are_imported_only_by_that_module` |
| A refused CV carries no pages; no original value survives redaction | `test_personal_data_left_after_redacting_refuses_the_cv`, `test_no_original_value_survives_anywhere_in_the_result` |
| A telemetry event cannot carry free text | `test_free_text_cannot_be_a_property` |
| A query without Tenant context returns nothing | `test_a_connection_without_context_sees_nothing` |
| Every relation the app role can read forces RLS or is a `security_invoker` view | `test_every_relation_the_app_can_reach_forces_row_level_security` |
| Only the `Database` seam opens a connection or sets the context | `test_only_the_database_seam_opens_a_connection_or_sets_context` |

The queue's security context gets its tests in #10.

## Alternatives considered

| Option | What it offers | Why not |
| :--- | :--- | :--- |
| One fork per client | Each client's code changes without touching the other's | Every fix lands twice, the forks drift apart, and RLS and redaction must be proved twice |
| Ports only at the three client seams | Fewer interfaces | Two teams' agents work in parallel; without the import contracts, nothing stops a module reaching into another's database tables |
| Build every point of the target architecture, including kill switches, caches and audit | A complete core | Each needs a production dependency the prototype lacks, and none is on the critical path for stages 04, 05 and 07 |
