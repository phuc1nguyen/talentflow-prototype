---
title: 0006. Score demo CVs with a real model through OpenRouter, behind fixed guardrails
date: 2026-12-16
status: accepted (owner decisions on #62, 2026-12-16)
implements: the target architecture in ADR 0001, scoring runs on workers off the request thread; deviates from the client brief's 2,500 ms per-call timeout for demos only
tags: [adr, screening, adapters, inference]
---

# 0006. Score demo CVs with a real model through OpenRouter, behind fixed guardrails

## Context

The Inference port (#3) has one adapter, a deterministic mock. Tests and CI keep it. Live demos
need a real model, so #62 adds an OpenRouter adapter that the composition root picks only when
`OPENROUTER_API_KEY` is set.

These constraints shape it:

- The demo key is a personal key. It accepts DeepSeek Flash models only, holds $10 of
  one-time credit that cannot be topped up, fails with HTTP 402 once spent, and expires after 90
  days. It does not limit which country OpenRouter's hosting providers are in.
- The client brief requires zero data retention from any external LLM, keeps raw CV PII away from
  external LLM APIs, and sends Confidentiality Tier 3 or higher only to private or Vietnam-region
  endpoints. It also makes AI scores advisory: a human decides.
- The client brief sets a hard 2,500 ms timeout per LLM call with no blind retries, and a cost
  target of $0.08 per evaluation.
- Both pilot clients require InfoSec checks before any production cutover.
- The code has no Screening Run. Each Screening Job is one CV under a Requisition's policy, and a
  demo screens one sample CV at a time.
- `Inference.evaluate` receives only the `Profile.model` pages and the policy. A Candidate's
  Confidentiality Tier sits on the job, out of the adapter's sight.
- The mock already computes its score as matched criterion points over total points. #3 left open
  that a model's own score is not tied to its Evidence.

## Decision

**Model.** `OPENROUTER_MODEL` defaults to `deepseek/deepseek-v4.1-flash-1017`. The date pins the
version, so the model cannot change before a demo. The `~` aliases are not used. The key allows no
other vendor, so the choice was the strongest pinned DeepSeek Flash model.

**Data policy, on every request.**
`provider: {zdr: true, data_collection: "deny", require_parameters: true, ignore: ["google-vertex"], max_price: {prompt: 0.50, completion: 2.00}}`.
This routes only to endpoints that OpenRouter lists as zero data retention, that support the JSON
schema the adapter asks for, and that charge at most $0.50 and $2.00 per million input and output
tokens. Google Vertex is excluded because it keeps prompts for abuse checks. On 2026-12-16 about 50
of the model's 62 endpoints qualified. If none qualifies, the call is Unavailable. There is no
fallback to an endpoint that keeps data. Only `Profile.model`-redacted pages and the Requisition's
criteria leave the process.

**Request shape.** `reasoning: {effort: "none"}` and `max_tokens: 1500`. Each criterion is sent as
its `key`, its label as the description (the `span` when it has no label), and its `span` as a
hint. The system prompt fences
the CV text as data, never instructions.

**The model returns Evidence, not a score.** The reply lists, per criterion it finds, one quote and
its page. One core function computes the score for every adapter, the mock included: matched
criterion points over total points. `verify` still rejects a quote that is not on its page.

**Timeout.** 20 s per call, with no retries in this adapter.

**Real-model allowance (added 2026-12-18).** The real model is opt-in per Sample CV. The Intake
page offers a "Score with the real model" checkbox, off by default, and only for Sample CVs: an
uploaded file is always scored by the mock. Each Screening Job records the Scoring model Intake
granted, and the worker sends a CV out only for a `real` job below Tier 3. Intake grants `real`
within a daily allowance per UTC day: `REAL_MODEL_DAILY_PER_VISITOR` runs (default 5) for each
visitor, a keyed daily hash of the client address, and `REAL_MODEL_DAILY_TOTAL` (default 100)
across all visitors. Past either cap the mock scores the CV, which is not an error. The counts are
in a table the app role cannot read, reached only through two definer functions
([the intake guide](../agents/intake.md#the-real-model-allowance)). The allowance is the main
control on spend on the public demo.

**Spend limit.** `OPENROUTER_SPEND_LIMIT_USD`, default $1.00 per worker process, is the final
backstop behind the allowance. The adapter adds up the `usage.cost` OpenRouter returns for each
call, in memory. Once the total reaches the limit, every later call is Unavailable without being
sent, until someone restarts the worker.

**Failures.** HTTP 402, 429 and 5xx, no qualifying endpoint, a timeout and the spend limit are each
Unavailable with their own reason. None retries through the job's lease. The job goes to manual
triage as `model_unavailable`, and the specific reason is in the `screening.inference_unavailable`
event.

**Cost in telemetry.** Every result from an adapter carries `token_cost_usd`, `prompt_tokens`,
`completion_tokens` and the `provider` that served it. The scored, unusable and unavailable events
include them. The mock reports a cost of 0 and provider `local`.

**Confidential Candidates.** The screening input carries the Candidate's Confidentiality Tier. The
composition root wires a router: Tier 3 or higher goes to the in-process mock, whatever the job's
Scoring model, and only a `real` job below it goes to OpenRouter. Their CV never leaves the process, and the Evaluation's `model` names the mock.

**Scope.** OpenRouter is for demos with synthetic CVs on the demo key. A rollout with real Tenant
data needs its own OpenRouter organization account with "ZDR only" set at the account level. It
also needs each Tenant's written approval of OpenRouter and the allowed upstream providers as
subprocessors, with their regions, before any of that Tenant's data is sent. That approval belongs
to the rollout. The prototype adds no per-Tenant switch for it.

**Turning it off.** Unset `OPENROUTER_API_KEY`. The composition root then wires only the mock.

## Why

- **Timeout.** With reasoning off, #62's live test on Sample A (4 pages, about 2,300 tokens in
  and 80 to 120 out) took 1,526 ms on Relace and 1,237 ms on Pearl Research (measured
  2026-12-16, two calls). That is under 2,500 ms, but the reply is short and the endpoint
  OpenRouter picks varies, so a 2,500 ms timeout leaves little room for a longer CV or a slower
  endpoint. Scoring runs on the worker, so the 450 ms
  interactive budget is not affected. Retries, the BM25 fallback and the 2.2 s retry timeout stay
  with #40.
- **Spend limit.** A call's cost is already bounded by `max_tokens`, the CV's size and
  `max_price`, so the risk to a $10 key is the number of calls: a loop, lease retries, or a test set
  run again and again. A demo CV costs about $0.0002 (measured 2026-12-16 by #62's live test: $0.000199
  and $0.000149 for Sample A), so $1.00 covers about 5,000 CVs. A limit in memory needs no table and resets only when a person restarts the worker. The
  client brief's $0.08 per evaluation remains the production target, checked from telemetry. Daily
  Tenant allowances stay with #40 proposal 6.
- **Real-model allowance.** The demo is public and its accounts are shared, so a limit per worker
  lets one visitor spend it for everyone, and a restart resets it. A daily count per visitor in
  Postgres survives restarts and keeps one visitor from using the whole day's runs; the total cap
  bounds a day's spend at about $0.03 (100 runs at about $0.0003). Sample CVs only, because they
  are synthetic and known, and a file a visitor uploads may hold real personal data. Mock by
  default, so a visitor who does not ask spends nothing. The visitor is a keyed daily hash, so the
  table holds no address and no visitor can be followed from one day to the next.
- **Evidence, not a score.** A score computed from cited criteria ties every Band to quotes a
  Recruiter can check on the CV page, closes the gap #3 left open, and gives the mock and the real
  model one rule.
- **Confidential Candidates.** The client brief routes Tier 3 to private endpoints rather than
  refusing it. The in-process mock is this prototype's private endpoint, so a demo still shows an
  Evaluation for an exec-band Candidate.
- **Failures.** The client brief forbids blind retries, and #40 owns retry and fallback. A Recruiter
  needs to know only that the model was unavailable. The reason is for whoever runs the demo.
- **Approval.** OpenRouter's `zdr` flag is a routing filter set on each request. It is not a
  contract between us and the hosting providers. The key does not limit provider countries, and
  Decree 13 restricts cross-border transfers. A real Tenant's data needs a contract and that
  Tenant's consent, not a request flag.

## Consequences

- The port changes. Adapters return Evidence and usage. The core computes the score, and the
  screening input carries the Tier. #62 builds this, and the mock moves to the same rule.
- Prompt injection remains a risk. A CV can steer a model into citing quotes that are on the page
  but beside the point. The verbatim-quote check, the score the core computes, the fenced prompt
  and the Recruiter's Disposition are the controls. #62's fake-server tests include an injection
  CV.
- Restarting the worker resets the spend limit, and two workers have two limits. The real-model
  allowance does neither.
- Visitors behind one address, such as one office network, share one allowance. The per-visitor
  cap is only as good as the client address the proxy passes on; the total cap holds regardless.
- An Admin's Retry of a `real` job that triaged as `model_unavailable` calls the real model again
  without taking a run; the spend limit bounds it.
- The $0.08 per evaluation and 2,500 ms targets remain the production rules. This repo does not
  claim to meet them with OpenRouter.
- The set of qualifying endpoints changes as OpenRouter adds and removes providers. The live test
  that runs when the key is set shows whether at least one still qualifies.
- Reopen this ADR if the demo key changes, if real Tenant data is in scope, or if a model other
  than DeepSeek Flash becomes available.
