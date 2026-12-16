"""The page dependencies: a recruiter page needs a bearer token or the sign-in cookie, a guest page
its path token."""

import time
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from support import TokenKeys

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import RECRUITER_COOKIE, RecruiterAuth, ReviewerAuth
from talentflow.adapters.identity.tokens import (
  JwtTokenVerifier,
  SigningKey,
  sign_claims,
  sign_guest,
  sign_recruiter,
)
from talentflow.core.identity import GuestReviewLinkId, Recruiter
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

SCOPE = RecruiterScope(
  tenant=TenantId("ten_silico"),
  pods=frozenset({ClientPodId("pod_alpha")}),
  clearance=ConfidentialityTier.restricted,
)
RECRUITER = Recruiter(ActorId("act_2c7hn5q8"), SCOPE)
SHORTLIST = ShortlistScope(tenant=TenantId("ten_silico"), shortlist=ShortlistId("shl_demo"))
LINK = GuestReviewLinkId("grl_demo")
GUEST_HEADERS = {"referrer-policy": "no-referrer", "cache-control": "no-store"}


def with_probes(app: FastAPI, base_url: str = "http://testserver") -> TestClient:
  @app.api_route("/probe/recruiter", methods=["GET", "POST"])
  def whoami(recruiter: RecruiterAuth) -> dict[str, object]:
    scope = recruiter.scope
    return {
      "actor": recruiter.actor.value,
      "tenant": scope.tenant.value,
      "clearance": scope.clearance.value,
    }

  @app.get("/guest/probe/{token}")
  def review(reviewer: ReviewerAuth) -> dict[str, object]:
    return {"link": reviewer.link.value, "shortlist": reviewer.scope.shortlist.value}

  return TestClient(app, base_url=base_url)


@pytest.fixture
def client(token_keys: TokenKeys) -> TestClient:
  verifier = JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )
  return with_probes(create_app(tokens=verifier))


def bearer(token: str) -> dict[str, str]:
  return {"Authorization": f"Bearer {token}"}


def test_a_recruiter_page_receives_the_tokens_actor_and_scope(
  client: TestClient, token_keys: TokenKeys
) -> None:
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))

  response = client.get("/probe/recruiter", headers=bearer(token))

  assert response.status_code == 200
  assert response.json() == {"actor": "act_2c7hn5q8", "tenant": "ten_silico", "clearance": 2}


@pytest.mark.parametrize(
  "headers",
  [{}, {"Authorization": "Basic dXNlcjpwYXNz"}, bearer("garbage"), bearer("")],
  ids=["no_header", "basic", "garbage_bearer", "empty_bearer"],
)
def test_a_recruiter_page_answers_401_without_a_valid_token(
  client: TestClient, headers: dict[str, str]
) -> None:
  response = client.get("/probe/recruiter", headers=headers)

  assert response.status_code == 401
  assert response.headers["www-authenticate"] == "Bearer"


def test_every_refused_recruiter_token_gets_401(client: TestClient, token_keys: TokenKeys) -> None:
  refused = [
    sign_guest(token_keys.guest, LINK, SHORTLIST),
    sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(minutes=-2)),
    sign_recruiter(SigningKey(), RECRUITER, lifetime=timedelta(hours=1)),
  ]

  statuses = {
    client.get("/probe/recruiter", headers=bearer(token)).status_code for token in refused
  }

  assert statuses == {401}


def test_a_guest_page_receives_the_reviewer(client: TestClient, token_keys: TokenKeys) -> None:
  token = sign_guest(token_keys.guest, LINK, SHORTLIST)

  response = client.get(f"/guest/probe/{token}")

  assert response.status_code == 200
  assert response.json() == {"link": "grl_demo", "shortlist": "shl_demo"}


def test_an_expired_guest_link_answers_410(client: TestClient, token_keys: TokenKeys) -> None:
  token = sign_guest(token_keys.guest, LINK, SHORTLIST, lifetime=timedelta(minutes=-2))

  response = client.get(f"/guest/probe/{token}")

  assert response.status_code == 410
  assert GUEST_HEADERS.items() <= response.headers.items()


def test_every_other_refused_guest_link_looks_the_same(
  client: TestClient, token_keys: TokenKeys
) -> None:
  genuine = sign_guest(token_keys.guest, LINK, SHORTLIST)
  header, payload, signature = genuine.split(".")
  now = int(time.time())
  too_long_lived = {
    "iss": "talentflow",
    "aud": "talentflow-guest",
    "iat": now,
    "exp": now + 73 * 3600,
    "jti": LINK.value,
    "tenant_id": "ten_silico",
    "shortlist_id": "shl_demo",
  }
  refused = [
    "not-a-token",
    f"{header}.{payload[:-2]}AA.{signature}",
    sign_claims(token_keys.guest, too_long_lived),
    sign_guest(SigningKey(), LINK, SHORTLIST),
    sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1)),
  ]

  responses = [client.get(f"/guest/probe/{token}") for token in refused]

  assert {(response.status_code, response.text) for response in responses} == {
    (404, '{"detail":"Not Found"}')
  }
  assert all(GUEST_HEADERS.items() <= response.headers.items() for response in responses)


def test_an_app_without_token_keys_serves_health_and_refuses_every_token(
  token_keys: TokenKeys,
) -> None:
  client = with_probes(create_app())
  recruiter = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  guest = sign_guest(token_keys.guest, LINK, SHORTLIST)

  assert client.get("/health").status_code == 200
  assert client.get("/probe/recruiter", headers=bearer(recruiter)).status_code == 401
  assert client.get(f"/guest/probe/{guest}").status_code == 404


ORIGIN = "http://127.0.0.1:8090"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}


@pytest.fixture
def loopback(token_keys: TokenKeys) -> TestClient:
  verifier = JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )
  return with_probes(create_app(tokens=verifier), ORIGIN)


def sign_in(client: TestClient, token: str) -> Response:
  return client.post("/sign-in", headers=SAME_ORIGIN, data={"token": token}, follow_redirects=False)


def test_signing_in_puts_the_token_in_a_strict_http_only_cookie_every_route_accepts(
  loopback: TestClient, token_keys: TokenKeys
) -> None:
  client = loopback
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))

  signed_in = sign_in(client, token)

  assert (signed_in.status_code, signed_in.headers["location"]) == (303, "/")
  cookie = signed_in.headers["set-cookie"].lower()
  assert cookie.startswith(f"{RECRUITER_COOKIE}={token}".lower())
  assert "httponly" in cookie and "samesite=strict" in cookie and "secure" not in cookie
  assert client.get("/probe/recruiter").json()["actor"] == "act_2c7hn5q8"
  assert client.post("/probe/recruiter", headers=SAME_ORIGIN).status_code == 200
  signed_out = client.post("/sign-out", headers=SAME_ORIGIN, follow_redirects=False)
  assert signed_out.status_code == 303
  assert client.get("/probe/recruiter").status_code == 401


def test_the_cookie_is_secure_on_any_host_but_loopback(token_keys: TokenKeys) -> None:
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  verifier = JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )
  client = TestClient(create_app(tokens=verifier), base_url="https://talentflow.invalid")
  headers = {"Origin": "https://talentflow.invalid", "Sec-Fetch-Site": "same-origin"}

  signed_in = client.post(
    "/sign-in", headers=headers, data={"token": token}, follow_redirects=False
  )

  assert signed_in.status_code == 303
  assert "; secure" in signed_in.headers["set-cookie"].lower()


def test_a_cookie_write_from_another_origin_is_refused_but_a_bearer_write_needs_no_origin(
  loopback: TestClient, token_keys: TokenKeys
) -> None:
  client = loopback
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  assert sign_in(client, token).status_code == 303

  for headers in (
    {},
    {"Origin": "http://elsewhere.invalid"},
    {"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"},
  ):
    assert client.post("/probe/recruiter", headers=headers).status_code == 403
  client.cookies.clear()
  assert client.post("/probe/recruiter", headers=bearer(token)).status_code == 200
  assert client.post("/probe/recruiter").status_code == 401


def test_sign_in_refuses_a_token_every_route_would_refuse(
  loopback: TestClient, token_keys: TokenKeys
) -> None:
  client = loopback
  now = int(time.time())
  without_sub = {
    "iss": "talentflow",
    "aud": "talentflow",
    "iat": now,
    "exp": now + 3600,
    "tenant_id": "ten_silico",
    "pod_ids": ["pod_alpha"],
    "clearance": 2,
  }

  for token in (
    "",
    "garbage",
    sign_claims(token_keys.recruiter, without_sub),
    sign_guest(token_keys.guest, LINK, SHORTLIST),
  ):
    refused = sign_in(client, token)
    assert refused.status_code == 401
    assert "set-cookie" not in refused.headers
    assert "This recruiter token is invalid or expired." in refused.text
  genuine = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  outside = {"Origin": "http://elsewhere.invalid", "Sec-Fetch-Site": "cross-site"}
  forged = client.post("/sign-in", headers=outside, data={"token": genuine})
  assert forged.status_code == 403
  assert "set-cookie" not in forged.headers
