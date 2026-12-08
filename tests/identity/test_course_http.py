"""The opt-in browser session, using loopback requests and real local signatures."""

import json
import re
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from stat import S_IMODE
from typing import cast

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from httpx2 import Response as HttpResponse
from support import TokenKeys

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import CourseRecruiterAuth, CourseReviewerAuth
from talentflow.adapters.http.course_security import COURSE_COOKIE, CourseBrowser
from talentflow.adapters.identity.course import COURSE_AUDIENCE, COURSE_SESSION_TTL, CourseSessions
from talentflow.adapters.identity.tokens import (
  ISSUER,
  JwtTokenVerifier,
  sign_claims,
  sign_guest,
  sign_recruiter,
)
from talentflow.core.identity import GuestReviewLinkId, Rejection
from talentflow.core.tenancy import (
  ConfidentialityTier,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

ORIGIN = "http://127.0.0.1:8090"
LOOPBACK = ("127.0.0.1", 40001)
CSRF_FIELD = re.compile(r'name="csrf" value="([^"]+)"')
CARBON = RecruiterScope(TenantId("ten_carbon_bank"), frozenset(), ConfidentialityTier.restricted)


def _browser(app: FastAPI, *, origin: str = ORIGIN) -> TestClient:
  return TestClient(app, base_url=origin, client=LOOPBACK)


def _course(token_keys: TokenKeys, path: Path, *, origin: str = ORIGIN) -> FastAPI:
  browser = CourseBrowser(origin, CourseSessions(token_keys.recruiter, path))
  app = create_app(
    course=browser,
    tokens=JwtTokenVerifier(
      recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
    ),
  )

  @app.get("/test-recruiter", include_in_schema=False)
  def recruiter(session: CourseRecruiterAuth) -> str:
    return session.actor_id.value

  @app.get("/test-reviewer", include_in_schema=False)
  def reviewer(session: CourseReviewerAuth) -> str:
    return session.scope.actor.value

  @app.post("/test-guest-form", include_in_schema=False)
  async def guest(request: Request) -> Response:
    async with request.form() as form:
      csrf = form.get("csrf")
    browser.require_form(request, csrf if isinstance(csrf, str) else "", purpose="guest_exchange")
    return Response(status_code=204)

  @app.get("/test-guest-form", include_in_schema=False)
  def guest_form(request: Request) -> Response:
    nonce = browser.form_nonce(request, purpose="guest_exchange")
    response = Response(nonce)
    browser.set_form_cookie(response, nonce, purpose="guest_exchange")
    return response

  return app


def _nonce(response: HttpResponse) -> str:
  field = CSRF_FIELD.search(response.text)
  assert field is not None
  return field[1]


def _credentials(path: Path) -> Mapping[str, str]:
  return cast("dict[str, str]", json.loads(path.read_text()))


def _sign_in(client: TestClient, credential: str, *, origin: str = ORIGIN) -> HttpResponse:
  return client.post(
    "/sign-in",
    data={"csrf": _nonce(client.get("/sign-in")), "credential": credential},
    headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
    follow_redirects=False,
  )


def test_course_sign_in_is_opt_in(token_keys: TokenKeys, tmp_path: Path) -> None:
  default = _browser(create_app())
  app = _course(token_keys, tmp_path / "credentials.json")
  course = _browser(app)

  assert default.get("/sign-in").status_code == 404
  response = course.get("/sign-in")
  assert response.status_code == 200
  assert response.headers["cache-control"] == "no-store"
  assert 'name="csrf"' in response.text
  assert set(app.openapi()["paths"]) == {"/health"}


def test_bootstrap_codes_are_private_one_use_and_role_scoped(
  token_keys: TokenKeys, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
  path = tmp_path / ".keys" / "credentials.json"
  app = _course(token_keys, path)
  assert S_IMODE(path.parent.stat().st_mode) == 0o700
  assert S_IMODE(path.stat().st_mode) == 0o600
  credentials = _credentials(path)
  assert len(credentials) == 9
  assert "CB_REVIEWER_STAGE05_ONLY" not in credentials
  signed_in = _browser(app)
  anonymous = _browser(app)
  response = _sign_in(signed_in, credentials["SI_RECRUITER"])

  assert response.status_code == 303
  assert response.headers["location"] == "/"
  assert response.headers["cache-control"] == "no-store"
  assert "HttpOnly" in response.headers["set-cookie"]
  assert "SameSite=strict" in response.headers["set-cookie"]
  assert "Max-Age=900" in response.headers["set-cookie"]
  assert "Domain=" not in response.headers["set-cookie"]
  assert signed_in.get("/test-recruiter").json() == "act_2c7hn5q8"
  assert signed_in.get("/test-reviewer").status_code == 403
  assert anonymous.get("/test-recruiter").status_code == 401
  assert _sign_in(anonymous, credentials["SI_RECRUITER"]).status_code == 401
  assert _sign_in(anonymous, credentials["CB_REVIEWER_A"]).status_code == 303
  assert anonymous.get("/test-recruiter").status_code == 403
  assert anonymous.get("/test-reviewer").json() == "act_3r8xn2q6"
  if any(value in caplog.text or value in response.text for value in credentials.values()):
    pytest.fail("A local bootstrap credential leaked")


def test_only_one_concurrent_exchange_consumes_the_code(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  path = tmp_path / "credentials.json"
  sessions = CourseSessions(token_keys.recruiter, path)
  code = _credentials(path)["SI_RECRUITER"]

  with ThreadPoolExecutor(max_workers=2) as workers:
    attempts = [workers.submit(sessions.exchange, code) for _ in range(2)]
    accepted = [future.result() is not None for future in attempts]

  assert accepted.count(True) == 1


def test_restart_resets_codes_and_keeps_an_unexpired_session(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  path = tmp_path / "credentials.json"
  old_app = _course(token_keys, path)
  old_codes = _credentials(path)
  client = _browser(old_app)
  assert _sign_in(client, old_codes["SI_RECRUITER"]).status_code == 303
  restarted = _course(token_keys, path)
  current = _browser(restarted)
  current.cookies.set(COURSE_COOKIE, client.cookies[COURSE_COOKIE])

  assert current.get("/test-recruiter").json() == "act_2c7hn5q8"
  assert _sign_in(_browser(restarted), old_codes["CB_T2"]).status_code == 401
  assert _sign_in(_browser(restarted), _credentials(path)["CB_T2"]).status_code == 303


def test_logout_requires_origin_and_bound_form_then_clears_the_cookie(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  path = tmp_path / "credentials.json"
  app = _course(token_keys, path)
  client = _browser(app)
  code = _credentials(path)["SI_RECRUITER"]
  assert _sign_in(client, code).status_code == 303
  form = {"csrf": _nonce(client.get("/sign-out"))}
  copied = client.cookies[COURSE_COOKIE]

  assert client.post("/sign-out", data=form).status_code == 403
  assert client.get("/test-recruiter").status_code == 200
  response = client.post("/sign-out", data=form, headers={"Origin": ORIGIN}, follow_redirects=False)

  assert response.status_code == 303
  assert client.get("/test-recruiter").status_code == 401
  independent = _browser(app)
  independent.cookies.set(COURSE_COOKIE, copied)
  assert independent.get("/test-recruiter").status_code == 200


def test_mutation_form_is_bound_to_the_current_actor_session(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  path = tmp_path / "credentials.json"
  client = _browser(_course(token_keys, path))
  credentials = _credentials(path)
  assert _sign_in(client, credentials["SI_RECRUITER"]).status_code == 303
  stale_form = {"csrf": _nonce(client.get("/sign-out"))}
  assert _sign_in(client, credentials["CB_T2"]).status_code == 303

  result = client.post("/sign-out", data=stale_form, headers={"Origin": ORIGIN})

  assert result.status_code == 403
  assert client.get("/test-recruiter").json() == "act_5y4js6t8"


@pytest.mark.parametrize(
  "headers,with_nonce,with_cookie",
  [
    ({}, True, True),
    ({"Origin": "http://elsewhere.invalid"}, True, True),
    ({"Origin": "null", "Sec-Fetch-Site": "same-origin"}, True, True),
    ({"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}, True, True),
    ({"Origin": ORIGIN}, False, True),
    ({"Origin": ORIGIN}, True, False),
  ],
)
def test_rejected_form_does_not_consume_the_code(
  token_keys: TokenKeys,
  tmp_path: Path,
  headers: dict[str, str],
  with_nonce: bool,
  with_cookie: bool,
) -> None:
  path = tmp_path / "credentials.json"
  app = _course(token_keys, path)
  code = _credentials(path)["SI_RECRUITER"]
  client = _browser(app)
  form = {"credential": code}
  if with_nonce:
    form["csrf"] = _nonce(client.get("/sign-in"))
  if not with_cookie:
    client.cookies.clear()

  assert client.post("/sign-in", headers=headers, data=form).status_code == 403
  assert _sign_in(_browser(app), code).status_code == 303


def test_guest_null_origin_requires_same_origin_fetch_and_its_own_form(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  app = _course(token_keys, tmp_path / "credentials.json")
  client, other = _browser(app), _browser(app)
  form = {"csrf": client.get("/test-guest-form").text}
  same_origin = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}

  assert client.post("/test-guest-form", data=form, headers=same_origin).status_code == 204
  assert client.post("/test-guest-form", data=form, headers={"Origin": "null"}).status_code == 403
  assert other.post("/test-guest-form", data=form, headers=same_origin).status_code == 403
  form["csrf"] = _nonce(client.get("/sign-in"))
  assert client.post("/test-guest-form", data=form, headers=same_origin).status_code == 403


def test_nonloopback_peer_and_unrecognized_host_fail_closed(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  path = tmp_path / "credentials.json"
  app = _course(token_keys, path)
  remote = TestClient(app, base_url=ORIGIN, client=("192.0.2.10", 40001))
  direct = _browser(app)
  code = _credentials(path)["CB_T2"]
  form = {"csrf": _nonce(direct.get("/sign-in")), "credential": code}

  assert remote.get("/health", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
  for host in ("localhost:8090", "127.0.0.1:8080", "example.invalid"):
    response = direct.post("/sign-in", headers={"Host": host, "Origin": ORIGIN}, data=form)
    assert response.status_code == 403
  assert _sign_in(direct, code).status_code == 303


def test_https_course_cookies_are_secure(token_keys: TokenKeys, tmp_path: Path) -> None:
  origin = "https://127.0.0.1:8090"
  path = tmp_path / "credentials.json"
  client = _browser(_course(token_keys, path, origin=origin), origin=origin)

  assert "Secure" in client.get("/sign-in").headers["set-cookie"]
  response = _sign_in(client, _credentials(path)["SI_RECRUITER"], origin=origin)
  assert "Secure" in response.headers["set-cookie"]
  assert client.get("/test-recruiter").status_code == 200


def test_bearer_invite_and_course_cookie_purposes_are_distinct(
  token_keys: TokenKeys, tmp_path: Path
) -> None:
  path = tmp_path / "credentials.json"
  app = _course(token_keys, path)
  client = _browser(app)
  token = sign_recruiter(token_keys.recruiter, CARBON, lifetime=timedelta(minutes=5))
  assert (
    client.get("/test-recruiter", headers={"Authorization": f"Bearer {token}"}).status_code == 401
  )

  invitation = sign_guest(
    token_keys.guest,
    GuestReviewLinkId("grl_fixture"),
    ShortlistScope(CARBON.tenant, ShortlistId("shl_fixture")),
  )
  for wrong in (token, invitation):
    client.cookies.set(COURSE_COOKIE, wrong)
    assert client.get("/test-recruiter").status_code == 401
  client.cookies.clear()
  assert _sign_in(client, _credentials(path)["CB_T2"]).status_code == 303

  verifier = JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )
  course_cookie = client.cookies[COURSE_COOKIE]
  recruiter_result = verifier.recruiter(course_cookie)
  reviewer_result = verifier.reviewer(course_cookie)
  assert isinstance(recruiter_result, Rejection)
  assert isinstance(reviewer_result, Rejection)


@pytest.mark.parametrize(
  "override",
  [
    {"purpose": "other"},
    {"tenant_id": "ten_silico"},
    {"actor_id": "act_missing"},
    {"exp": 1},
  ],
)
def test_course_cookie_requires_current_valid_registry_claims(
  token_keys: TokenKeys, tmp_path: Path, override: dict[str, str | int]
) -> None:
  app = _course(token_keys, tmp_path / "credentials.json")
  client = _browser(app)
  now = datetime.now(UTC)
  claims = {
    "iss": ISSUER,
    "aud": COURSE_AUDIENCE,
    "purpose": "course_actor",
    "actor_id": "act_5y4js6t8",
    "tenant_id": "ten_carbon_bank",
    "sid": "x" * 43,
    "iat": int(now.timestamp()),
    "exp": int((now + COURSE_SESSION_TTL).timestamp()),
  }
  client.cookies.set(COURSE_COOKIE, sign_claims(token_keys.recruiter, claims | override))

  assert client.get("/test-recruiter").status_code == 401
