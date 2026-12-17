---
title: Identity
date: 2026-12-06
tags: [agents, identity, shared-kernel, http]
status: active
---

# Identity

`core/identity`, `adapters/identity/`, `adapters/http/auth.py` and `adapters/http/sign_in.py`
own who is acting. A Recruiter presents a recruiter token, as a bearer header or through the
sign-in cookie. A guest presents a guest token in a link: a Guest Review Link to one Shortlist (05),
or a scorecard grant for one Panel assignment (07). Sharing issues and revokes Guest Review Links;
Scorecards issues scorecard grants.

## Recruiter and guest JWTs

| Kind | Audience | Claims | Becomes |
|---|---|---|---|
| Recruiter | `talentflow` | `sub` (an `act_` id), `tenant_id`, `pod_ids`, `clearance` | `Recruiter` |
| Guest Review Link (05) | `talentflow-guest` | `tenant_id`, `shortlist_id`, `jti` (a `grl_` id) | `ShortlistReviewer` |
| Scorecard grant (07) | `talentflow-guest` | `tenant_id`, `assignment_id` and `jti`, the same `asg_` id | `PanelReviewer` |

Both use Ed25519 and issuer `talentflow`. The recruiter and guest key families are separate.
A `Recruiter` is the actor id from `sub` and the `RecruiterScope`. Every audit column that records
who acted (Dispositions, Shortlist approvals, sharing publications) takes
`recruiter.actor`. A recruiter token without a valid `act_` id in `sub` is refused as `bad_claims`.

Both guest kinds share one audience, one key family and one verifier: one guest auth path. A guest
token carries exactly one scope claim, `shortlist_id` or `assignment_id`. Each kind's claims model
forbids the other's claim, so a token with both, or neither, is refused as `bad_claims`, and so is
a scorecard token whose `jti` differs from its `assignment_id`. `reviewer(token)` returns
`Reviewer`, the union `ShortlistReviewer | PanelReviewer`, and a route asks for its own kind.

A guest token lives at most 72 hours from its signed `iat` to `exp`. The sharing issuer calls
`sign_guest` with the issuance time from the scoped Postgres transaction, and Scorecards calls
`sign_scorecard_guest` with the grant's own issue and expiry times. Verification allows 30
seconds of clock leeway. On every guest request, the module also checks the token's grant row: Sharing
that it is not revoked and has not expired on the database clock, Scorecards that it has not
expired. See
[the token adapter](../../src/talentflow/adapters/identity/tokens.py) and
[the sharing guide](sharing.md) and [the scorecards guide](scorecards.md).

The `TokenVerifier` port verifies recruiter tokens through `recruiter(token)` and guest tokens
through `reviewer(token)`. Each returns its principal or a `Rejection`.

## In a page handler

```python
@pages.router.get("/candidates")
def candidates(request: Request, recruiter: RecruiterAuth) -> HTMLResponse: ...


@guest.router.get("/{token}")
def review(request: Request, reviewer: ShortlistReviewerAuth) -> HTMLResponse: ...
```

A guest page that renders its own refusal page calls `shortlist_reviewer(request, token)` or
`panel_reviewer(request, token)` and catches the `HTTPException`, as both guest routes do.

| Dependency | Reads the token from | On refusal |
|---|---|---|
| `RecruiterAuth` | `Authorization: Bearer`, else the `talentflow_recruiter` cookie | 401 with `WWW-Authenticate: Bearer`, for every reason |
| `SignedInRecruiter` | the same, for a page that also renders signed out | `None` |
| `ShortlistReviewerAuth`, `PanelReviewerAuth` | the guest route's `{token}` path parameter | 410 when the token expired; 404 with one body for every other reason, the other guest kind's token included |

The reason goes to the log, and the token never does. Guest refusals send
`Referrer-Policy: no-referrer` and `Cache-Control: no-store`, as guest pages do. Verification
does not check the grant row: sharing checks `reviewer.link` before it reads the Shortlist, and
scorecards opens the assignment in `reviewer.scope` on the database clock.

## Signing in from a browser

`GET /sign-in` shows the demo accounts as cards: Recruiters grouped by Tenant, and the two Admins
in a separate section below, shown disabled until the Admin pages (#51) exist. The catalog is code,
not a table: frozen dataclasses in
[`adapters/identity/demo_accounts.py`](../../src/talentflow/adapters/identity/demo_accounts.py),
each with an actor id, a synthetic name and one line on what switching to it demonstrates. The four
Recruiters reuse the actor ids and scopes of `tests/support.py`.

Picking a Recruiter card posts its actor id to `POST /sign-in`. The server signs the recruiter token
`just token` would sign for that actor and scope, with the key from `RECRUITER_SIGNING_KEY_PATH`,
and puts it in the `talentflow_recruiter` cookie, which is HttpOnly, SameSite=Strict, and Secure on
every host but `localhost`, `127.0.0.1` and `::1`. An Admin or unknown actor id gets 400. Every
route then verifies the cookie with the same `TokenVerifier` as a bearer token, so row-level
security sees exactly that scope. The cookie holds the token itself, so it stops working when the
token expires after 8 hours, and nothing is stored on the server.

There is no demo-mode switch: anyone who can open the page can sign in as any demo account, a
trade-off the prototype accepts (#53). A signed-in Recruiter who opens `/sign-in` is sent to the
app. `POST /sign-out` clears the cookie and returns to `/sign-in`. The frame's account menu shows
the demo account's name, or the actor id for a token outside the catalog, such as one from
`just token`.

A state-changing request that authenticates with the cookie must come from the app's own origin:
`Origin` must equal the request's scheme and host, and `Sec-Fetch-Site`, when present, must be
`same-origin`. Anything else gets 403. SameSite=Strict keeps the cookie off cross-site requests,
and this check also refuses a sibling origin on the same site. A bearer request needs neither
header. Sign-in and sign-out check the origin the same way. See
[the HTTP auth dependencies](../../src/talentflow/adapters/http/auth.py) and
[the sign-in pages](../../src/talentflow/adapters/http/sign_in.py).

## Settings

`RECRUITER_TOKEN_KEYS` and `GUEST_TOKEN_KEYS` hold each family's public keys as JWKS JSON, one key or
two during a rotation, each `kid` its RFC 7638 thumbprint. Set both or neither: one alone stops
startup. Serving the app needs both, plus `GUEST_SIGNING_KEY_PATH`, the PEM that sharing signs Guest
Review Links with, which must match `GUEST_TOKEN_KEYS`, and `RECRUITER_SIGNING_KEY_PATH`, the PEM
the sign-in page signs demo accounts' tokens with, which must match `RECRUITER_TOKEN_KEYS`.
`create_app()` without a verifier uses `RefuseAllTokens`, so page tests run with no keys and every
token is refused; without a `recruiter_key`, picking an account answers 503.

## Tokens for local use

`just token recruiter ten_silico --actor act_2c7hn5q8 --pod pod_7p2m --clearance 2` and
`just token guest ten_silico shl_demo --hours 24` print one synthetic token each. `--actor` is
required and becomes `sub`. `just token keys recruiter` prints the JWKS for a kind. Keys live in
`.keys/`, which is gitignored, and are made on first use. `just dev` serves the app verifying
against them and signing demo accounts' tokens with `.keys/recruiter.pem`.

## Tests

The `token_keys` fixture makes fresh Ed25519 keys per run, one per family. The token tests check
signing, audience separation, claim validation (`sub` included) and expiry with synthetic
credentials. `tests/identity/test_http_auth.py` checks the sign-in cookie, its flags and the origin
check, and picking, refusing and signing out on `/sign-in`. `tests/identity/test_demo_accounts.py`
picks each Recruiter account on the app `build_app` serves against Postgres and checks the cookie's
verified scope. `tests/support.py` mints a token for each synthetic actor in `ACTORS`, most of which
are not demo accounts, and its `sign_in` puts the token in the client's cookie.
