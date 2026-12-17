---
title: Telemetry
date: 2026-12-04
tags: [agents, telemetry, shared-kernel]
status: active
---

# Telemetry

`core/telemetry` is part of the shared kernel: both owners review changes to it. Every module emits
usage events through its `EventSink` port to prove the impact statements; operational logs are a
separate concern.

## The event

| Field | What it holds |
|---|---|
| `event_name` | `module.what_happened`, past tense: `screening.evaluation_scored` |
| `ui_trigger` | The UI control a person used, snake_case, or none for background work |
| `tenant_context` | The Tenant and, if any, the Client Pod, as `Ref`s |
| `properties` | Measurements and references, keyed by snake_case names |
| `event_id`, `occurred_at`, `schema_version` | Set when the event is built |

## No raw personal data, by construction

A property value is a number, a boolean, a `StrEnum` member or a `Ref`. A plain string raises
`TypeError` when the event is built, so a name, email, phone number or CV passage cannot reach a
sink. A `Ref` is a lowercase id whose prefix is a `RefKind` (`ten_`, `pod_`, `req_`, `cand_`,
`eval_`, `shl_`, `grl_`, `job_`, `act_`, `ssl_`, `pan_`, `rub_`, `scd_`, `asg_`, `dbf_`).
Build a Ref from an opaque stored ID. Validation checks the identifier's shape. Add a kind to
[`RefKind`](../../src/talentflow/core/telemetry/model.py) when a new ID appears and preserve
existing names.

## Units ride in the name

`latency_ms`, `duration_sec`, `token_cost_usd`, `cache_hit` (a boolean). A metric without a unit
suffix is a count.

## Sinks

- `adapters/telemetry/json_lines.py`: one JSON line per event; never raises.
- `adapters/telemetry/memory.py`: the most recent events, read per Tenant, newest first. Tests use
  it.

## The live event console

`/telemetry/` (**Events** in the navigation) shows the signed-in Recruiter's events, newest first,
and htmx swaps in `/telemetry/live` every 3 seconds. It reads the tail of `TELEMETRY_PATH`
([`adapters/telemetry/console.py`](../../src/talentflow/adapters/telemetry/console.py)), because
the worker is a separate process whose events never reach the web app's memory. It keeps the
Recruiter's Tenant, and of that Tenant only the events outside any Client Pod or in one of the
Recruiter's, whose `confidentiality_tier` is at or below the Recruiter's Clearance, as row-level
security does for the Screening pages. An event without a tier is hidden, which fails closed for a
refused approval and for lines written before events carried one. A line that does not parse is skipped, and the page escapes every value.

Above the events, the page computes the 04 CV Screening figures by #19's formulas over the same
events in the file's tail: time to screen a CV and model latency (p50 and p95), reviewer step time, the overall manual triage
rate (not split by reason), AI cost per Evaluation and the share of pages parsed among readable
CVs. Beside them it computes the 07 Blind Scorecards figures from `scorecards.panel_revealed`:
feedback wait per Candidate (p50 and p95 of `duration_sec`) and the share of Scorecards submitted
before the Reveal ([scorecards](scorecards.md#events)).

A Tenant's Admin has the same console at `/admin/telemetry/` (**Events** in the Admin navigation),
refreshed from `/admin/telemetry/live`. `scoped_events` takes the `AdminScope` and keeps every
event of the Admin's Tenant, in every Client Pod and tier and with no tier at all, such as
`tenancy.ai_scoring_switched`, and nothing of the other Tenant. Events carry no personal data
(#18), so the Admin sees operations, never people.

Which events prove which impact statement is decided in the map's impact-events ticket.
