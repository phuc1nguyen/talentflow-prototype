---
title: Tenancy
date: 2026-12-06
tags: [agents, tenancy, shared-kernel, postgres]
status: active
---

# Tenancy

`core/tenancy`, `adapters/postgres/` and every migration are joint: both owners review changes to
them. Postgres row-level security decides what each request or job may read. Python code only says
who is asking, as a `Scope`.

## The Scope

| Type | What it holds | Built from |
|---|---|---|
| `RecruiterScope` | `tenant`, `pods` (a frozenset, empty at Carbon Bank), `clearance` | a verified recruiter token, or a job row |
| `ShortlistScope` | `tenant`, published `shortlist` | a verified guest token |
| `AssignmentScope` | `tenant`, one Panel `assignment` (a scorecard grant, `asg_`) | a verified guest token (07) |
| `AdminScope` | `tenant` only | a verified Admin token |

A Scope is a plain frozen value. A job row stores the enqueuing Recruiter's Scope, and the worker
rebuilds it before it reads anything (ADR 0002). A Scope never comes from a request field. Port
methods that read Candidates take a `RecruiterScope`, so passing a Reviewer's Scope is a type
error. Neither guest Scope carries a Clearance, so `app.clearance()` is NULL for both, and neither
does an `AdminScope`.

## Stored ids

Every stored id is a `TypedId` subclass whose value is a telemetry `Ref` as it is: `ten_silico`,
`pod_alpha`, `cand_01jd8x4r2k`. An event takes `id.ref`. The migration's CHECK constraints accept
the same shape. The Tenants are `ten_carbon_bank` (integrated) and `ten_silico` (standalone),
seeded by migration 0001. Client Pods and Exclusivity Locks are fixture data; no screen creates
them yet.

`ConfidentialityTier` is an `IntEnum`: 1 `standard`, 2 `restricted`, 3 `exec_band_l9`. A
Recruiter's Clearance is the highest tier they may see.

## Reaching the database

A store takes a `Database` and opens one `database.transaction(scope)` per port method. Put every
statement that must be atomic inside one method. The transaction sets `app.tenant_id`,
`app.pod_ids`, `app.clearance`, `app.shortlist_id`, `app.assignment_id` and `app.admin` with
`set_config(..., true)` before the first statement. A setting the
Scope does not grant is `''`. Never open a connection yourself,
and never name a setting: `tests/test_conventions.py` fails on both outside
`adapters/postgres/__init__.py`. Transactions use read committed.

`Database` requires a non-owner login with inherited `talentflow_app` privileges. It rejects
privileged logins, including superusers and roles with BYPASSRLS or CREATEROLE, and any member of
a role that owns a definer function, such as `talentflow_panel_reader`.

Tenancy's own tables are described for SQLAlchemy Core in `adapters/postgres/tenancy/tables.py`.
Only tenancy's adapters and tests import it; another module reaches Client Pods and Exclusivity
Locks through the `app.*` functions.

## A tenant table

Copy `tests/tenancy/stand_in.py`. In the module's migration:

1. `ENABLE` and `FORCE ROW LEVEL SECURITY`.
2. One `FOR SELECT TO talentflow_app` policy per read rule, built only from the `app.*`
   functions: `app.tenant_id()`, `app.pod_ids()` (the empty array when unset),
   `app.clearance()` (NULL unless the setting is 1, 2 or 3), `app.shortlist_id()`,
   `app.assignment_id()` (migration 0005), `app.is_admin()` (migration 0006),
   `app.within_clearance(tier)` and `app.foreign_lock_taken_at(candidate_id)`. Every policy
   starts with `tenant_id = app.tenant_id()`.
3. An `INSERT` or `UPDATE` policy only for what the module writes. A Candidate write keeps the tier
   within Clearance in `WITH CHECK`, and refuses a Candidate another pod has locked. The `USING`
   clause of an `UPDATE` policy checks the row before the write, so lowering a tier needs
   Clearance at or above the current one.
4. Grant the app role exactly the commands it uses.
5. A view is `WITH (security_invoker = true)`; without it the view reads as its owner.

Each `app.*` function returns NULL, false or the empty array when its setting is missing, so a
policy built from them sees nothing without context.
`test_every_relation_the_app_can_reach_forces_row_level_security` checks every table and view the
app role can reach, at head, with no edit for a new table.
For row scopes with an optional pod, `app.recruiter_can_access(tenant, pod, tier)` checks clearance
and requires an integrated Tenant for null pods or the current pod for standalone Tenants. Migration
0001 defines it with the other shared functions.

## The Admin scope

A Tenant's Admin works in an `AdminScope`: `app.tenant_id` is the Tenant, `app.admin` is `'true'`,
and the pods and Clearance settings are empty. `app.is_admin()` is true only for that exact value,
so it fails closed for every other Scope and for a connection with no context. Migration 0006
opens three things to it, each keyed on `app.tenant_id()` and `app.is_admin()`:

- `screening_jobs` `SELECT`: every Client Pod and Confidentiality Tier of the Tenant's jobs.
- `screening_jobs` `UPDATE` (`admin_retry`): `USING` takes only a job in manual triage for a
  retryable reason (`ai_disabled`, `model_unavailable`, `model_no_evidence` since migration 0008,
  `attempts_exhausted`), and `WITH CHECK`
  lets the new row only be `queued` with `attempt = 0` and no reason. Any other write, or a retry of
  another reason, changes no row or fails.
- `tenants` `UPDATE` of `ai_scoring_enabled` only (`admin_switch` and a column grant). A
  recruiter Scope updates no row.

Every Candidate, CV upload, Evaluation, Disposition and approval policy needs a Clearance or a
Client Pod, so an `AdminScope` reads none of those rows; `tests/test_admin_scope.py` proves it
with seeded rows. An Admin sees operations, not people.

## The AI scoring switch

Each Tenant has one AI scoring switch, `tenants.ai_scoring_enabled`, on by default. The
`AiScoringSwitch` port (`core/tenancy/switch.py`) reads it under any Scope, since every Scope
reads its own Tenant's row, and lets the Tenant's Admin set it.
`adapters/postgres/tenancy/switch.py` implements it, and `ai_scoring_enabled(connection, tenant)`
reads it on a caller's scoped connection, so the screening worker reads it in the same transaction
as the CV ([screening](screening.md)). A row the scope cannot read counts as off.

The Admin flips it on `/admin/tenancy/`. Setting it to the value it already has changes nothing and
emits nothing. A change emits, after commit:

| Event | Trigger | Context | Properties |
| :--- | :--- | :--- | :--- |
| `tenancy.ai_scoring_switched` | `switch_ai_scoring` | the Tenant, no Client Pod | `actor`, `enabled` |

While it is off, Intake and Screening show the Tenant's Recruiters a notice
(`layouts/_ai_scoring_notice.html`, fed by `ai_scoring_off` in `adapters/http/tenancy/`).

## Locked Candidates

Row-level security filters rows, not columns, so a Candidate is two tables, and both are hidden
from the app while another Client Pod holds an Exclusivity Lock:

- `candidates`: id, tier, CV hash, skills, seniority. The app reads a row within Clearance only
  when no other pod holds a lock on it, so another pod never learns a locked Candidate's tier or
  CV hash.
- `candidate_details`: everything else. It reaches the tier through `candidates`, so Clearance is
  checked in one place.

Search reads the `candidate_directory` view, which lists every Candidate within Clearance, locked
or not, with `locked_at` and `locked` and nothing else. The view is `security_invoker`; it reads
`app.candidate_directory()`, a definer function owned by `talentflow_directory_reader`, the only
role whose policy shows locked rows. A Candidate's page joins the two tables. The app role reads
only its own pods' lock rows, because another pod's row would name the pod.
`app.foreign_lock_taken_at` returns only the date. A Recruiter with no pods sees every active lock
as another pod's.

## Roles and migrations

| Role | Login | What it is |
|---|---|---|
| `talentflow_app` | no | what every policy names; the app's login role is a member |
| `talentflow_lock_reader` | no | owns `app.foreign_lock_taken_at`; reads the Tenant's lock rows |
| `talentflow_directory_reader` | no | owns `app.candidate_directory`; reads Candidate ids and tiers within Clearance, locked or not |
| `talentflow_panel_reader` | no | owns `app.scorecard_assignment_panel`, `app.scorecard_revealed_at` and `app.scorecard_assignment_count`; reads Panel, assignment and submission ids and times in the Tenant |
| the schema owner | yes | runs migrations; needs CREATEROLE the first time, not superuser |

`just migrate` runs every migration against `MIGRATION_DATABASE_URL`, logged in as the schema
owner. The roles belong to the cluster. Migrations create them if missing, validate existing
roles and leave them in place on downgrade. The migration owner gets membership in the lock
reader, directory reader and panel reader roles without INHERIT, so the owner never picks up
their policies.

Locally, the schema owner creates one login in `talentflow_app` after migration, and the app
connects as it. See [the README](../../README.md#run-it-locally).

## Tests

`tests/conftest.py` starts `postgres:16` once per run, migrates a template database as the
non-superuser `talentflow_owner`, and copies it for each test. The `database` fixture is the real
`Database`, logged in as a member of `talentflow_app`. `postgres.bypassing_rls()` loads fixtures; never
assert visibility through it.
