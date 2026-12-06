---
title: Identity
date: 2026-12-06
tags: [agents, identity, shared-kernel, http]
status: active
---

# Identity

`core/identity`, `adapters/identity/` and `adapters/http/auth.py` are joint: both owners review
changes to them. Default authentication verifies recruiter bearer and guest invitation tokens.
The opt-in course demo adds local actor sign-in. Sharing owns issuance and revocation of Guest
Review Links.

## Recruiter and guest JWTs

| Kind | Audience | Claims | Becomes |
|---|---|---|---|
| Recruiter | `talentflow` | `tenant_id`, `pod_ids`, `clearance` | `RecruiterScope` |
| Guest invitation | `talentflow-guest` | `tenant_id`, `shortlist_id`, `jti` (a `grl_` id) | `Reviewer` |
| Guest continuation (course demo) | `talentflow-guest-session` | `tenant_id`, `shortlist_id`, `sid`, `purpose: "guest_continuation"` | `GuestContinuation` |

All three use Ed25519 and issuer `talentflow`. The recruiter and guest key families are separate.
An invitation lives at most 72 hours from its signed `iat` to `exp`. The course issuer calls
`sign_guest` with the issuance time from the scoped Postgres transaction. Invitation verification
allows 30 seconds of clock leeway. Sharing checks durable grant expiry at exchange.

`sign_guest_session` and `verify_guest_session` use the configured local guest key and the
continuation audience and purpose. The continuation lasts at most 15 minutes and ends by
the grant expiry. Its verifier checks both timestamps with zero leeway and requires a scoped
tenant, publication and random session handle. The host-only, HttpOnly, SameSite Strict cookie
is used at the clean `/guest/sharing/view` route. Sharing checks the hashed handle and active
grant in Postgres for every view. See [the token adapter](../../src/talentflow/adapters/identity/tokens.py)
and [the sharing guide](sharing.md).

The `TokenVerifier` port verifies recruiter bearer tokens through `recruiter(token)` and guest
invitations through `reviewer(token)`. Each returns its principal or a `Rejection`. A continuation
uses its own verifier and cannot be exchanged as an invitation.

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

`RECRUITER_TOKEN_KEYS` and `GUEST_TOKEN_KEYS` hold each family's public keys as JWKS JSON, one key or
two during a rotation, each `kid` its RFC 7638 thumbprint. Set both or neither: one alone stops
startup. With neither, `create_app()` uses `RefuseAllTokens`, so the app and its tests run with no
keys and every token is refused.

## Tokens for development

`just token recruiter ten_silico --pod pod_alpha --clearance 2` and
`just token guest ten_silico shl_demo --hours 24` print one token each. `just token keys recruiter`
prints the JWKS for a kind. Keys live in `.keys/`, which is gitignored, and are made on first use.
`just dev` serves the app verifying against them.

## Tests

The `token_keys` fixture makes fresh Ed25519 keys per run, one per family. The token tests check
signing, audience separation, claim validation and expiry with synthetic credentials. The
sharing HTTP tests verify that an expired continuation returns 410 without exposing the packet.

## Local course actors

`just demo` installs localhost sign-in for synthetic actors. It replaces the ignored
`.keys/course-credentials.json` file at startup with mode `0600` and one bootstrap code per
actor. Each code is consumed once per running process. Use a separate browser profile for
each session. See [the actor registry](../../src/talentflow/adapters/identity/course.py).

A signed course cookie expires after 15 minutes. The app resolves its actor and tenant against
the current registry, which supplies the Recruiter or Reviewer scope. Keep the recruiter PEM
and corresponding JWKS fixed to preserve an unexpired cookie across a restart. Logout clears the
browser cookie. A copy of the old cookie remains usable until its original expiry. The existing
recruiter bearer and guest invitation authorities retain their existing interfaces.

`CourseRecruiterAuth` provides the verified actor and recruiter scope.
`CourseReviewerAuth` provides the reviewer actor scope for later assignment checks. The
dedicated Carbon Bank debrief actor will still need an explicit panel assignment when scorecards
land. See [the HTTP auth dependencies](../../src/talentflow/adapters/http/auth.py) and
[the tenancy guide](tenancy.md).
