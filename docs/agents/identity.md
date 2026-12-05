---
title: Identity
date: 2026-12-06
tags: [agents, identity, shared-kernel, http]
status: active
---

# Identity

`core/identity`, `adapters/identity/` and `adapters/http/auth.py` are joint: both owners review
changes to them. A token says who is acting. There is no login flow; issuing and revoking Guest
Review Links stays in sharing.

## Two token kinds

| Kind | Audience | Claims | Becomes |
|---|---|---|---|
| Recruiter | `talentflow` | `tenant_id`, `pod_ids`, `clearance` | `RecruiterScope` |
| Guest | `talentflow-guest` | `tenant_id`, `shortlist_id`, `jti` (a `grl_` id) | `Reviewer` |

Both are Ed25519 JWTs with issuer `talentflow`, and the claim names match the database settings
they become. Each kind has its own key set, so the guest key the app holds to issue links cannot
sign a recruiter token that verifies. A guest token lives at most
`GUEST_REVIEW_LINK_LIFETIME_MAX` (72h), measured on its signed `iat` and `exp`; `sign_guest`
raises past it. `adapters/identity/tokens.py` is the only module that knows the wire format: the
verifier, `sign_recruiter` and `sign_guest` all live there.

The `TokenVerifier` port has one method per kind, `recruiter(token)` and `reviewer(token)`. Each
returns its principal or a `Rejection`, and never raises.

## In a page handler

```python
@pages.router.get("/candidates")
def candidates(request: Request, recruiter: RecruiterAuth) -> HTMLResponse: ...


@guest.router.get("/{token}")
def review(request: Request, reviewer: ReviewerAuth) -> HTMLResponse: ...
```

| Dependency | Reads the token from | On refusal |
|---|---|---|
| `RecruiterAuth` | `Authorization: Bearer` | 401 with `WWW-Authenticate: Bearer`, for every reason |
| `ReviewerAuth` | the guest route's `{token}` path parameter | 410 when the link expired; 404 with one body for every other reason |

The reason goes to the log, and the token never does. Guest refusals send
`Referrer-Policy: no-referrer` and `Cache-Control: no-store`, as guest pages do. Verification
does not check revocation: sharing checks `reviewer.link` before it reads the Shortlist.

## Settings

`RECRUITER_TOKEN_KEYS` and `GUEST_TOKEN_KEYS` hold each kind's public keys as JWKS JSON, one key or
two during a rotation, each `kid` its RFC 7638 thumbprint. Set both or neither: one alone stops
startup. With neither, `create_app()` uses `RefuseAllTokens`, so the app and its tests run with no
keys and every token is refused.

## Tokens for development

`just token recruiter ten_silico --pod pod_alpha --clearance 2` and
`just token guest ten_silico shl_demo --hours 24` print one token each. `just token keys recruiter`
prints the JWKS for a kind. Keys live in `.keys/`, which is gitignored, and are made on first use.
`just dev` serves the app verifying against them.

## Tests

The `token_keys` fixture makes fresh Ed25519 keys per run, one per kind, and tests sign with the
same adapter functions. `sign_claims` signs any claims, valid or not, to forge the tokens the
verifier must refuse.
