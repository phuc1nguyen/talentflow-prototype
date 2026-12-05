"""The page dependencies: a recruiter page needs a bearer token, a guest page its path token."""

import time
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from support import TokenKeys

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import RecruiterAuth, ReviewerAuth
from talentflow.adapters.identity.tokens import (
  JwtTokenVerifier,
  SigningKey,
  sign_claims,
  sign_guest,
  sign_recruiter,
)
from talentflow.core.identity import GuestReviewLinkId
from talentflow.core.tenancy import (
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
SHORTLIST = ShortlistScope(tenant=TenantId("ten_silico"), shortlist=ShortlistId("shl_demo"))
LINK = GuestReviewLinkId("grl_demo")
GUEST_HEADERS = {"referrer-policy": "no-referrer", "cache-control": "no-store"}


def with_probes(app: FastAPI) -> TestClient:
  @app.get("/probe/recruiter")
  def whoami(recruiter: RecruiterAuth) -> dict[str, object]:
    return {"tenant": recruiter.tenant.value, "clearance": recruiter.clearance.value}

  @app.get("/guest/probe/{token}")
  def review(reviewer: ReviewerAuth) -> dict[str, object]:
    return {"link": reviewer.link.value, "shortlist": reviewer.scope.shortlist.value}

  return TestClient(app)


@pytest.fixture
def client(token_keys: TokenKeys) -> TestClient:
  verifier = JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )
  return with_probes(create_app(tokens=verifier))


def bearer(token: str) -> dict[str, str]:
  return {"Authorization": f"Bearer {token}"}


def test_a_recruiter_page_receives_the_tokens_scope(
  client: TestClient, token_keys: TokenKeys
) -> None:
  token = sign_recruiter(token_keys.recruiter, SCOPE, lifetime=timedelta(hours=1))

  response = client.get("/probe/recruiter", headers=bearer(token))

  assert response.status_code == 200
  assert response.json() == {"tenant": "ten_silico", "clearance": 2}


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
    sign_recruiter(token_keys.recruiter, SCOPE, lifetime=timedelta(minutes=-2)),
    sign_recruiter(SigningKey(), SCOPE, lifetime=timedelta(hours=1)),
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
    sign_recruiter(token_keys.recruiter, SCOPE, lifetime=timedelta(hours=1)),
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
  recruiter = sign_recruiter(token_keys.recruiter, SCOPE, lifetime=timedelta(hours=1))
  guest = sign_guest(token_keys.guest, LINK, SHORTLIST)

  assert client.get("/health").status_code == 200
  assert client.get("/probe/recruiter", headers=bearer(recruiter)).status_code == 401
  assert client.get(f"/guest/probe/{guest}").status_code == 404
