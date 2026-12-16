---
title: 0006. Score demo CVs with a real model through OpenRouter, behind fixed guardrails
date: 2026-12-16
status: accepted (owner decisions on #62, 2026-12-16)
implements: course ADR-2026-001, scoring runs on workers off the request thread; deviates from the data room's 2,500 ms per-call timeout and $0.08 per-evaluation ceiling for demos only
tags: [adr, screening, adapters, inference]
---

# 0006. Score demo CVs with a real model through OpenRouter, behind fixed guardrails

## Context

The Inference port (#3) has one adapter, a deterministic mock. Tests and CI keep it. Live demos
need a real model, so #62 adds an OpenRouter adapter that the composition root picks only when
`OPENROUTER_API_KEY` is set.

Four constraints shape it:

- The demo key is a personal course key. It accepts DeepSeek Flash models only, holds $10 of
  one-time credit that cannot be topped up, fails with HTTP 402 once spent, and expires after 90
  days. It does not limit which country OpenRouter's hosting providers are in.
- The data room requires zero data retention from any external LLM, keeps raw CV PII away from
  external LLM APIs, and sends confidentiality tier 3 or higher only to private or Vietnam-region
  endpoints (`05_tech_sandbox/5.4_security_compliance_nfrs.md`, DOC-5.4 §3).
- The data room sets a hard 2,500 ms timeout per LLM call with no blind retries
  (`05_tech_sandbox/sandbox/ai_kit/safety_and_fallback_rules.md`, GOV-AI-SAFE §1), and a cost
  ceiling of $0.08 per evaluation (DOC-5.4 §4.2).
- Both pilot clients require InfoSec checks before any production cutover
  (`01_commercial/1.2_pricing_slas_and_risks.md`, DOC-1.2 §5).

## Decision

**Model.** `OPENROUTER_MODEL` defaults to `deepseek/deepseek-v4.1-flash-1017`. The date pins the
version, so the model cannot change before a demo. The `~` aliases are not used. The key allows no
other vendor, so the choice was the strongest pinned DeepSeek Flash model.

**Data policy, on every request.**
`provider: {zdr: true, data_collection: "deny", require_parameters: true, ignore: ["google-vertex"]}`.
This routes only to endpoints that OpenRouter lists as zero data retention and that support the JSON
schema the adapter asks for. Google Vertex is excluded because it keeps prompts for abuse checks.
On 2026-12-16 about 50 of the model's 62 endpoints qualified. If none qualifies, the call is
`Unavailable`. There is no fallback to an endpoint that keeps data. Only `Profile.model`-redacted
pages and the Requisition's criteria leave the process.

**Request shape.** `reasoning: {effort: "none"}` and `max_tokens: 1500`, so the model does not
bill thinking tokens and a bad prompt cannot produce a long reply.

**Timeout.** 20 s per call, with no retries in this adapter. A timeout is `Unavailable`.

**Per-run cost ceiling.** $0.50 per Screening Run, set by `OPENROUTER_RUN_CEILING_USD`. The adapter
adds up the `usage.cost` OpenRouter returns for each call. Once a Run's total reaches the ceiling,
every remaining CV in that Run is `Unavailable` (cost ceiling) and is not sent. An HTTP 402 is
`Unavailable` (credit exhausted).

**Confidential Candidates.** A Candidate with Confidentiality Tier 3 or higher is never sent to
OpenRouter. Their result is `Unavailable` (confidential), even in a demo with synthetic data. The
mock still scores them.

**Scope.** OpenRouter is for demos with synthetic CVs on the course key. A rollout with real Tenant
data needs its own OpenRouter organization account with "ZDR only" set at the account level. It
also needs each Tenant's written approval of OpenRouter and the allowed upstream providers as
subprocessors, with their regions, before any of that Tenant's data is sent. That approval belongs
to the rollout. The prototype adds no per-Tenant switch for it.

**Turning it off.** Unset `OPENROUTER_API_KEY`. The composition root then picks the mock.

## Why

- **Timeout.** With reasoning off, a reply of about 800 tokens takes 3 to 8 s depending on the
  endpoint OpenRouter picks (**Assumed**: no measurement yet; #62's live test records it). A 2,500 ms timeout would fail most real calls. Scoring runs on the
  worker, so the 450 ms interactive budget is not affected. Retries, the BM25 fallback and the
  2.2 s retry timeout stay with #40.
- **Cost ceiling.** The data room formula allows $12 for a 150-CV Run, which is more than the whole
  key. A Run costs about $0.001 per CV, about $0.16 for 150 CVs (**Assumed**: about 4k tokens in and 800 out
  at $0.15 and $0.60 per million; #62's live test records the real cost), so $0.50 is about three times a
  full Run. A normal demo never reaches it, and a runaway loop or a mistyped expensive model stops
  after spending at most $0.50. Tenant allowances stay with #40 proposal 6.
- **Confidential Candidates.** Refusing them in the adapter keeps the data-flow claim in this ADR
  true without relying on anyone to remember a rule.
- **Approval.** OpenRouter's `zdr` flag is a routing filter set on each request. It is not a
  contract between us and the hosting providers. The key does not limit provider countries, and
  Decree 13 restricts cross-border transfers. A real Tenant's data needs a contract and that
  Tenant's consent, not a request flag.

## Consequences

- `UnavailableReason` gains `cost_ceiling`, `credit_exhausted` and `confidential`, and the worker
  needs the Run and the Candidate's tier when it calls the adapter. #62 settles how.
- The $0.08 per evaluation and 2,500 ms targets remain the production rules. This repo does not
  claim to meet them with OpenRouter.
- The set of qualifying endpoints changes as OpenRouter adds and removes providers. The live test
  that runs when the key is set shows whether at least one still qualifies.
- Reopen this ADR if the demo key changes, if real Tenant data is in scope, or if a model other
  than DeepSeek Flash becomes available.
