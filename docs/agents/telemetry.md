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
`run_`, `eval_`, `shl_`, `grl_`, `job_`, `act_`, `ssl_`, `pan_`, `rub_`, `int_`, `scd_`).
Build a Ref from an opaque stored ID. Validation checks the identifier's shape. Add a kind to
[`RefKind`](../../src/talentflow/core/telemetry/model.py) when a new ID appears and preserve
existing names.

## Units ride in the name

`latency_ms`, `duration_sec`, `token_cost_usd`, `cache_hit` (a boolean). A metric without a unit
suffix is a count.

## Sinks

- `adapters/telemetry/json_lines.py`: one JSON line per event; never raises.
- `adapters/telemetry/memory.py`: the most recent events, read per Tenant, newest first. Tests use
  it, and the live console will read it.

Which events prove which impact statement is decided in the map's impact-events ticket.
