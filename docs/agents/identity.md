---
title: Identity
date: 2026-12-06
tags: [agents, identity, shared-kernel, http]
status: active
---

# Identity

`core/identity`, `adapters/identity/`, `adapters/http/auth.py` and `adapters/http/sign_in.py`
own who is acting. A Recruiter presents a recruiter token, and a Tenant's Admin an Admin token,
each as a bearer header or through its own sign-in cookie. A guest presents a guest token in a link: a Guest Review Link to one Shortlist (05),
or a scorecard grant for one Panel assignment (07). Sharing issues and revokes Guest Review Links;
Scorecards issues scorecard grants.

## Recruiter, Admin and guest JWTs

| Kind | Audience | Claims | Becomes |
|---|---|---|---|
| Recruiter | `talentflow` | `sub` (an `act_` id), `tenant_id`, `pod_ids`, `clearance` | `Recruiter` |
| Admin | `talentflow-admin` | `sub` (an `act_` id), `tenant_id` | `Admin` |
| Guest Review Link (05) | `talentflow-guest` | `tenant_id`, `shortlist_id`, `jti` (a `grl_` id) | `ShortlistReviewer` |
| Scorecard grant (07) | `talentflow-guest` | `tenant_id`, `assignment_id` and `jti`, the same `asg_` id | `PanelReviewer` |

All use Ed25519 and issuer `talentflow`. The recruiter, Admin and guest key families are separate.
A `Recruiter` is the actor id from `sub` and the `RecruiterScope`. Every audit column that records
who acted (Dispositions, Shortlist approvals, sharing publications) takes
`recruiter.actor`. A recruiter token without a valid `act_` id in `sub` is refused as `bad_claims`.

An `Admin` is the actor id from `sub` and an `AdminScope`: one Tenant, with no Client Pods and no
Clearance. There is no `role` claim: the kind is the audience and the key family, so a recruiter
route refuses an Admin token and an Admin route refuses a recruiter token, even when one key signed
both. Each claims model forbids extra claims, so an Admin token carrying `pod_ids`, `clearance` or
`role` is refused as `bad_claims`. The Tenant's [row-level security](tenancy.md#the-admin-scope)
decides what an Admin reads.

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

The `TokenVerifier` port verifies recruiter tokens through `recruiter(token)`, Admin tokens
through `admin(token)` and guest tokens through `reviewer(token)`. Each returns its principal or a
`Rejection`.

## In a page handler

```python
@pages.router.get("/candidates")
def candidates(request: Request, recruiter: RecruiterAuth) -> HTMLResponse: ...


@admin_pages.router.get("/")
def home(request: Request, admin: AdminAuth) -> HTMLResponse: ...


@guest.router.get("/{token}")
def review(request: Request, reviewer: ShortlistReviewerAuth) -> HTMLResponse: ...
```

A guest page that renders its own refusal page calls `shortlist_reviewer(request, token)` or
`panel_reviewer(request, token)` and catches the `HTTPException`, as both guest routes do.

| Dependency | Reads the token from | On refusal |
|---|---|---|
| `RecruiterAuth` | `Authorization: Bearer`, else the `talentflow_recruiter` cookie | 401 with `WWW-Authenticate: Bearer`, for every reason |
| `SignedInRecruiter` | the same, for a page that also renders signed out | `None` |
| `AdminAuth` | `Authorization: Bearer`, else the `talentflow_admin` cookie | 401 with `WWW-Authenticate: Bearer`, for every reason |
| `SignedInAdmin` | the same, for the sign-in page | `None` |
| `ShortlistReviewerAuth`, `PanelReviewerAuth` | the guest route's `{token}` path parameter | 410 when the token expired; 404 with one body for every other reason, the other guest kind's token included |

The reason goes to the log, and the token never does. Guest refusals send
`Referrer-Policy: no-referrer` and `Cache-Control: no-store`, as guest pages do. Verification
does not check the grant row: sharing checks `reviewer.link` before it reads the Shortlist, and
scorecards opens the assignment in `reviewer.scope` on the database clock.

## Signing in from a browser

`GET /sign-in` shows the demo accounts as cards: Recruiters grouped by Tenant, and the two Admins,
one per Tenant, in a separate section below. The catalog is code,
not a table: frozen dataclasses in
[`adapters/identity/demo_accounts.py`](../../src/talentflow/adapters/identity/demo_accounts.py),
each with an actor id, a synthetic name and one line on what switching to it demonstrates. The four
Recruiters reuse the actor ids and scopes of `tests/support.py`.

Picking a card posts its actor id to `POST /sign-in`. For a Recruiter, the server signs the
recruiter token `just token` would sign for that actor and scope, with the key from
`RECRUITER_SIGNING_KEY_PATH`, puts it in the `talentflow_recruiter` cookie and opens `/`. For an
Admin, it signs an Admin token with the key from `ADMIN_SIGNING_KEY_PATH`, puts it in the
`talentflow_admin` cookie and opens `/admin/`. Both cookies are HttpOnly, SameSite=Strict, and
Secure on every host but `localhost`, `127.0.0.1` and `::1`. An unknown actor id gets 400. Every
route then verifies its kind's cookie with the same `TokenVerifier` as a bearer token, so
row-level security sees exactly that scope. A cookie holds the token itself, so it stops working
when the token expires after 8 hours, and nothing is stored on the server.

The two cookies are separate, so one browser can hold a Recruiter and an Admin at once: the demo
flips the AI scoring switch in one tab and screens a CV in the other, with no sign-out.

There is no demo-mode switch: anyone who can open the page can sign in as any demo account, a
trade-off the prototype accepts (#53). `GET /sign-in` always shows the picker, so a signed-in
Recruiter can still sign in as an Admin and the reverse. `GET /sign-in?kind=recruiter` sends a
signed-in Recruiter to `/`, and `?kind=admin` sends a signed-in Admin to `/admin/`; the frame's
**Sign in** button uses the first. `POST /sign-out` clears only the recruiter cookie and
`POST /admin/sign-out` only the Admin cookie; both return to `/sign-in`. The frame's account menu
shows the demo account's name, or the actor id for a token outside the catalog, such as one from
`just token`.

A state-changing request that authenticates with the cookie must come from the app's own origin:
`Origin` must equal the request's scheme and host, and `Sec-Fetch-Site`, when present, must be
`same-origin`. Anything else gets 403. SameSite=Strict keeps the cookie off cross-site requests,
and this check also refuses a sibling origin on the same site. A bearer request needs neither
header. Sign-in and sign-out check the origin the same way. See
[the HTTP auth dependencies](../../src/talentflow/adapters/http/auth.py) and
[the sign-in pages](../../src/talentflow/adapters/http/sign_in.py).

## Settings

`RECRUITER_TOKEN_KEYS`, `GUEST_TOKEN_KEYS` and `ADMIN_TOKEN_KEYS` hold each family's public keys as
JWKS JSON, one key or two during a rotation, each `kid` its RFC 7638 thumbprint. Set all three or
none: a partial set stops startup. Serving the app needs all three, plus `GUEST_SIGNING_KEY_PATH`,
the PEM that sharing signs Guest Review Links with, which must match `GUEST_TOKEN_KEYS`, and
`RECRUITER_SIGNING_KEY_PATH` and `ADMIN_SIGNING_KEY_PATH`, the PEMs the sign-in page signs demo
accounts' tokens with, which must match `RECRUITER_TOKEN_KEYS` and `ADMIN_TOKEN_KEYS`.
`create_app()` without a verifier uses `RefuseAllTokens`, so page tests run with no keys and every
token is refused; without the `recruiter_key` or `admin_key` for its kind, picking an account
answers 503.

## Tokens for local use

`just token recruiter ten_silico --actor act_2c7hn5q8 --pod pod_7p2m --clearance 2`,
`just token admin ten_silico --actor act_8s3vn6q1` and
`just token guest ten_silico shl_demo --hours 24` print one synthetic token each. `--actor` is
required and becomes `sub`. `just token keys recruiter` prints the JWKS for a kind. Keys live in
`.keys/`, which is gitignored, and are made on first use. `just dev` serves the app verifying
against them and signing demo accounts' tokens with `.keys/recruiter.pem` and `.keys/admin.pem`.

## Tests

The `token_keys` fixture makes fresh Ed25519 keys per run, one per family, and
`token_keys.verifier()` verifies all three. The token tests check signing, audience separation,
claim validation (`sub` included) and expiry with synthetic credentials.
`tests/identity/test_http_auth.py` checks both sign-in cookies, their flags and the origin check,
picking, refusing and signing out on `/sign-in`, and that each kind's routes refuse the
other kind's token. `tests/test_pages.py` walks every recruiter and Admin route with the other
kind's token. `tests/identity/test_demo_accounts.py` picks each Recruiter and Admin account on the
app `build_app` serves against Postgres and checks the cookie's verified scope. `tests/support.py` mints a token for each synthetic actor in `ACTORS`, most of which
are not demo accounts, and its `sign_in` puts the token in the client's cookie.
