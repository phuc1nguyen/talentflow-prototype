"""The page dependencies: a recruiter or Admin page needs a bearer token or its kind's sign-in
cookie, a guest page its path token. Signing in picks a demo account, whose token the server signs
into its kind's cookie."""

import time
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from support import TokenKeys

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import (
  ADMIN_COOKIE,
  RECRUITER_COOKIE,
  AdminAuth,
  PanelReviewerAuth,
  RecruiterAuth,
  ShortlistReviewerAuth,
)
from talentflow.adapters.identity.tokens import (
  SigningKey,
  sign_admin,
  sign_claims,
  sign_guest,
  sign_recruiter,
  sign_scorecard_guest,
)
from talentflow.core.identity import Admin, GuestReviewLinkId, Recruiter
from talentflow.core.tenancy import (
  ActorId,
  AdminScope,
  AssignmentId,
  AssignmentScope,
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
ADMIN = Admin(ActorId("act_8s3vn6q1"), AdminScope(TenantId("ten_silico")))
SHORTLIST = ShortlistScope(tenant=TenantId("ten_silico"), shortlist=ShortlistId("shl_demo"))
LINK = GuestReviewLinkId("grl_demo")
ASSIGNMENT = AssignmentScope(TenantId("ten_silico"), AssignmentId("asg_demo"))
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

  @app.api_route("/probe/admin", methods=["GET", "POST"])
  def whoami_admin(admin: AdminAuth) -> dict[str, object]:
    return {"actor": admin.actor.value, "tenant": admin.scope.tenant.value}

  @app.get("/guest/probe/{token}")
  def review(reviewer: ShortlistReviewerAuth) -> dict[str, object]:
    return {"link": reviewer.link.value, "shortlist": reviewer.scope.shortlist.value}

  @app.get("/guest/panel-probe/{token}")
  def score(reviewer: PanelReviewerAuth) -> dict[str, object]:
    return {"assignment": reviewer.scope.assignment.value}

  return TestClient(app, base_url=base_url)


@pytest.fixture
def client(token_keys: TokenKeys) -> TestClient:
  verifier = token_keys.verifier()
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


def test_each_guest_route_refuses_the_other_routes_token(
  client: TestClient, token_keys: TokenKeys
) -> None:
  shortlist = sign_guest(token_keys.guest, LINK, SHORTLIST)
  panel = sign_scorecard_guest(token_keys.guest, ASSIGNMENT)

  assert client.get(f"/guest/panel-probe/{panel}").json() == {"assignment": "asg_demo"}
  for refused in (
    client.get(f"/guest/probe/{panel}"),
    client.get(f"/guest/panel-probe/{shortlist}"),
  ):
    assert (refused.status_code, refused.text) == (404, '{"detail":"Not Found"}')
    assert GUEST_HEADERS.items() <= refused.headers.items()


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
  app = create_app(
    tokens=token_keys.verifier(), recruiter_key=token_keys.recruiter, admin_key=token_keys.admin
  )
  return with_probes(app, ORIGIN)


def pick(client: TestClient, actor: str, headers: dict[str, str] = SAME_ORIGIN) -> Response:
  return client.post("/sign-in", headers=headers, data={"actor": actor}, follow_redirects=False)


def test_picking_an_account_puts_its_token_in_a_strict_http_only_cookie_every_route_accepts(
  loopback: TestClient,
) -> None:
  client = loopback

  signed_in = pick(client, "act_2c7hn5q8")

  assert (signed_in.status_code, signed_in.headers["location"]) == (303, "/")
  cookie = signed_in.headers["set-cookie"].lower()
  assert cookie.startswith(f"{RECRUITER_COOKIE}=")
  assert "httponly" in cookie and "samesite=strict" in cookie and "secure" not in cookie
  assert client.get("/probe/recruiter").json()["actor"] == "act_2c7hn5q8"
  assert client.post("/probe/recruiter", headers=SAME_ORIGIN).status_code == 200


def test_the_picker_sends_back_only_the_kind_already_signed_in(loopback: TestClient) -> None:
  client = loopback
  assert pick(client, "act_2c7hn5q8").status_code == 303

  recruiter = client.get("/sign-in?kind=recruiter", follow_redirects=False)
  admin = client.get("/sign-in?kind=admin", follow_redirects=False)
  picker = client.get("/sign-in", follow_redirects=False)

  assert (recruiter.status_code, recruiter.headers["location"]) == (303, "/")
  assert admin.status_code == picker.status_code == 200
  assert 'name="actor" value="act_8s3vn6q1"' in picker.text
  assert pick(client, "act_8s3vn6q1").status_code == 303
  admin = client.get("/sign-in?kind=admin", follow_redirects=False)
  assert (admin.status_code, admin.headers["location"]) == (303, "/admin/")


def test_picking_an_admin_signs_its_token_into_its_own_cookie(loopback: TestClient) -> None:
  client = loopback

  signed_in = pick(client, "act_8s3vn6q1")

  assert (signed_in.status_code, signed_in.headers["location"]) == (303, "/admin/")
  cookie = signed_in.headers["set-cookie"].lower()
  assert cookie.startswith(f"{ADMIN_COOKIE}=")
  assert "httponly" in cookie and "samesite=strict" in cookie
  assert client.get("/probe/admin").json() == {"actor": "act_8s3vn6q1", "tenant": "ten_silico"}
  assert client.post("/probe/admin", headers=SAME_ORIGIN).status_code == 200
  assert (
    client.post("/probe/admin", headers={"Origin": "http://elsewhere.invalid"}).status_code == 403
  )
  assert client.get("/probe/recruiter").status_code == 401


def test_a_recruiter_and_an_admin_stay_signed_in_together_and_sign_out_apart(
  loopback: TestClient,
) -> None:
  client = loopback
  assert pick(client, "act_2c7hn5q8").status_code == 303
  assert pick(client, "act_8s3vn6q1").status_code == 303
  assert client.get("/probe/recruiter").status_code == client.get("/probe/admin").status_code == 200

  signed_out = client.post("/admin/sign-out", headers=SAME_ORIGIN, follow_redirects=False)

  assert (signed_out.status_code, signed_out.headers["location"]) == (303, "/sign-in")
  assert client.get("/probe/admin").status_code == 401
  assert client.get("/probe/recruiter").json()["actor"] == "act_2c7hn5q8"
  assert pick(client, "act_8s3vn6q1").status_code == 303
  assert client.post("/sign-out", headers=SAME_ORIGIN).status_code == 200
  assert client.get("/probe/recruiter").status_code == 401
  assert client.get("/probe/admin").json()["actor"] == "act_8s3vn6q1"


def test_each_kinds_routes_refuse_the_other_kinds_token(token_keys: TokenKeys) -> None:
  client = with_probes(create_app(tokens=token_keys.verifier()))
  recruiter = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  admin = sign_admin(token_keys.admin, ADMIN, lifetime=timedelta(hours=1))

  assert client.get("/probe/admin", headers=bearer(admin)).status_code == 200
  assert client.get("/probe/recruiter", headers=bearer(recruiter)).status_code == 200
  assert client.get("/probe/admin", headers=bearer(recruiter)).status_code == 401
  assert client.get("/probe/recruiter", headers=bearer(admin)).status_code == 401
  client.cookies.set(RECRUITER_COOKIE, admin)
  client.cookies.set(ADMIN_COOKIE, recruiter)
  assert client.get("/probe/admin").status_code == 401
  assert client.get("/probe/recruiter").status_code == 401


def test_signing_out_clears_the_cookie_and_returns_to_the_picker(loopback: TestClient) -> None:
  client = loopback
  assert pick(client, "act_2c7hn5q8").status_code == 303

  signed_out = client.post("/sign-out", headers=SAME_ORIGIN, follow_redirects=False)

  assert (signed_out.status_code, signed_out.headers["location"]) == (303, "/sign-in")
  assert client.get("/probe/recruiter").status_code == 401
  picker = client.get("/sign-in", follow_redirects=False)
  assert picker.status_code == 200
  assert 'name="actor" value="act_2c7hn5q8"' in picker.text


def test_the_cookie_is_secure_on_any_host_but_loopback(token_keys: TokenKeys) -> None:
  verifier = token_keys.verifier()
  app = create_app(tokens=verifier, recruiter_key=token_keys.recruiter)
  client = TestClient(app, base_url="https://talentflow.invalid")
  headers = {"Origin": "https://talentflow.invalid", "Sec-Fetch-Site": "same-origin"}

  signed_in = pick(client, "act_2c7hn5q8", headers)

  assert signed_in.status_code == 303
  assert "; secure" in signed_in.headers["set-cookie"].lower()


def test_a_cookie_write_from_another_origin_is_refused_but_a_bearer_write_needs_no_origin(
  loopback: TestClient, token_keys: TokenKeys
) -> None:
  client = loopback
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  client.cookies.set(RECRUITER_COOKIE, token)

  for headers in (
    {},
    {"Origin": "http://elsewhere.invalid"},
    {"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"},
  ):
    assert client.post("/probe/recruiter", headers=headers).status_code == 403
  client.cookies.clear()
  assert client.post("/probe/recruiter", headers=bearer(token)).status_code == 200
  assert client.post("/probe/recruiter").status_code == 401


def test_sign_in_refuses_an_unknown_actor_a_pasted_token_and_another_origin(
  loopback: TestClient, token_keys: TokenKeys
) -> None:
  client = loopback
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  outside = {"Origin": "http://elsewhere.invalid", "Sec-Fetch-Site": "cross-site"}
  picker = client.get("/sign-in").text

  refused = [
    pick(client, "act_6c4md2k7"),
    pick(client, ""),
    client.post("/sign-in", headers=SAME_ORIGIN, data={"token": token}, follow_redirects=False),
    pick(client, "act_2c7hn5q8", outside),
  ]

  assert [response.status_code for response in refused] == [400, 400, 400, 403]
  assert all("set-cookie" not in response.headers for response in refused)
  assert 'value="act_6c4md2k7"' not in picker
  assert 'name="token"' not in picker


def test_picking_an_account_without_a_signing_key_is_unavailable(token_keys: TokenKeys) -> None:
  verifier = token_keys.verifier()
  client = TestClient(create_app(tokens=verifier), base_url=ORIGIN)

  assert pick(client, "act_2c7hn5q8").status_code == 503
  assert pick(client, "act_8s3vn6q1").status_code == 503
