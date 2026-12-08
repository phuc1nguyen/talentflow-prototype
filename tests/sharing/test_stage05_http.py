"""Seeded Stage 05 through the course listener and a real application-role database."""

import hashlib
import html
import json
import logging
import re
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import SecretStr
from sqlalchemy import text
from support import CARBON_BANK, Postgres, TokenKeys

from talentflow.__main__ import build_app
from talentflow.adapters.http.course_security import COURSE_COOKIE
from talentflow.adapters.identity.tokens import (
  GUEST_AUDIENCE,
  ISSUER,
  GuestContinuation,
  JwtTokenVerifier,
  sign_claims,
  sign_guest,
  sign_guest_session,
  verify_guest_session,
)
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.sharing import BoundSharingStore
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists
from talentflow.adapters.postgres.shortlists.seed import (
  REFERENCE_SCOPE,
  approve_fixture_replacement,
  seed_stage05,
)
from talentflow.config import Settings
from talentflow.core.identity import Reviewer
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
)

ORIGIN = "http://127.0.0.1:8090"
LOOPBACK = ("127.0.0.1", 40001)
FORM_HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
GUEST_HEADERS = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}
COOKIE = "talentflow_guest_session"
VIEW = "/guest/sharing/view"
REFERENCE = "ssl_7f2pk4x8"
OTHER_PACKET = "ssl_6b3zr7j2"
OTHER_POD = "ssl_3v6nb2w9"
WITHDRAWAL = "ssl_9q4pn2s5"
CARBON = "ssl_5d8mr3h7"
SAFE_LINE = "Đối soát nhật ký / audit trail reconciliation"
RAW_ONLY = (
  "Đắc Vân Lam",
  "Dac Van Lam",
  "cv-marker@bp02.invalid",
  "+84 91 000 0000",
  "37 fixture credits",
  "Kiteglass Sample Works",
  "fixture-s05-si-seeded-cv.pdf",
  "cand_9v3bn8h6",
)
CSRF = re.compile(r'name="csrf" value="([^"]+)"')
INVITATION = re.compile(r'<input\b[^>]*name="invitation"[^>]*>')
INPUT_VALUE = re.compile(r'\bvalue="([^"]+)"')
COUNTS = text("""
  SELECT (SELECT count(*) FROM sharing_publications),
    (SELECT count(*) FROM sharing_grants), (SELECT count(*) FROM sharing_operations),
    (SELECT count(*) FROM sharing_read_sessions)
""")


@dataclass
class Demo:
  settings: Settings
  keys_path: Path
  stack: ExitStack

  def app(self) -> FastAPI:
    return build_app(self.settings, local_keys=self.keys_path)

  def browser(
    self, app: FastAPI, *, alias: str | None = None, stack: ExitStack | None = None
  ) -> TestClient:
    browser = (stack or self.stack).enter_context(TestClient(app, base_url=ORIGIN, client=LOOPBACK))
    if alias is not None:
      credentials = cast(
        "dict[str, str]", json.loads((self.keys_path / "course-credentials.json").read_text())
      )
      response = browser.post(
        "/sign-in",
        headers=FORM_HEADERS,
        data={"csrf": _nonce(browser.get("/sign-in")), "credential": credentials[alias]},
        follow_redirects=False,
      )
      assert response.status_code == 303
    return browser


@pytest.fixture
def demo(
  postgres: Postgres, database: Database, token_keys: TokenKeys, tmp_path: Path
) -> Iterator[Demo]:
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
        INSERT INTO client_pods (id, tenant_id, name)
        VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod'),
               ('pod_8v6n', 'ten_silico', 'Comparison Pod')
      """)
    )
  seed_stage05(database)
  for name, key in (("recruiter", token_keys.recruiter), ("guest", token_keys.guest)):
    path = tmp_path / f"{name}.pem"
    path.write_bytes(key.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    path.chmod(0o600)
  settings = Settings(
    local_demo_mode=True,
    host="127.0.0.1",
    port=8090,
    recruiter_token_keys=token_keys.recruiter.key_set(),
    guest_token_keys=token_keys.guest.key_set(),
    guest_signing_key_path=tmp_path / "guest.pem",
    database_url=SecretStr(postgres.app_url),
  )
  with ExitStack() as stack:
    yield Demo(settings, tmp_path, stack)


def _nonce(response: Response) -> str:
  match = CSRF.search(response.text)
  if match is None:
    pytest.fail("Expected a browser CSRF form")
  return html.unescape(match[1])


def _form(browser: TestClient, *, source: str = REFERENCE, revision: int = 1) -> dict[str, str]:
  return {
    "csrf": _nonce(browser.get("/sharing/")),
    "operation_key": uuid4().hex,
    "source": source,
    "revision": str(revision),
  }


def _rendered_form(
  picker: Response, action: str, source: str, *, revision: int = 1
) -> dict[str, str]:
  for markup in re.findall(
    rf'<form method="post" action="/sharing/{re.escape(action)}">(.*?)</form>',
    picker.text,
    flags=re.DOTALL,
  ):
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]+)"', markup))
    if fields.get("source") == source and fields.get("revision") == str(revision):
      return {name: html.unescape(value) for name, value in fields.items()}
  pytest.fail(f"Expected a {action} form for the selected revision")


def _mutate(
  browser: TestClient,
  action: str,
  form: dict[str, str],
  *,
  headers: Mapping[str, str] = FORM_HEADERS,
) -> Response:
  return browser.post(f"/sharing/{action}", headers=headers, data=form, follow_redirects=False)


def _invitation(response: Response) -> str:
  assert response.status_code == 200
  match = INVITATION.search(response.text)
  if match is None:
    pytest.fail("Expected a new invitation in the committed response")
  value = INPUT_VALUE.search(match[0])
  if value is None or "readonly" not in match[0]:
    pytest.fail("Expected a read-only field for the invitation")
  parsed = urlsplit(html.unescape(value[1]))
  if f"{parsed.scheme}://{parsed.netloc}" != ORIGIN or not parsed.path.startswith(
    "/guest/sharing/"
  ):
    pytest.fail("Invitation must point to the loopback guest route")
  if parsed.query or parsed.fragment:
    pytest.fail("Invitation unexpectedly has a query or fragment")
  return parsed.path


def _reviewer(invitation: str, keys: TokenKeys) -> Reviewer:
  verifier = JwtTokenVerifier(
    recruiter_keys=keys.recruiter.key_set(), guest_keys=keys.guest.key_set()
  )
  result = verifier.reviewer(invitation.rsplit("/", 1)[-1])
  if not isinstance(result, Reviewer):
    pytest.fail("Published invitation could not be verified")
  return result


def _confirm_form(browser: TestClient, invitation: str) -> Response:
  page = browser.get(invitation)
  assert page.status_code == 200
  _assert_guest_headers(page)
  _assert_absent(
    contents=page.text,
    forbidden=(invitation.rsplit("/", 1)[-1], "Candidate A", SAFE_LINE, *RAW_ONLY),
  )
  return page


def _exchange(browser: TestClient, invitation: str) -> Response:
  return _confirm(browser, invitation, _nonce(_confirm_form(browser, invitation)))


def _confirm(
  browser: TestClient,
  invitation: str,
  csrf: str,
  *,
  headers: Mapping[str, str] = GUEST_HEADERS,
) -> Response:
  return browser.post(invitation, headers=headers, data={"csrf": csrf}, follow_redirects=False)


def _assert_absent(*, contents: str, forbidden: tuple[str, ...]) -> None:
  # Assert without introspection so a failing test cannot print a URL or cookie.
  if any(value in contents for value in forbidden):
    pytest.fail("Private material appeared at the sharing boundary")


def _assert_guest_headers(response: Response) -> None:
  assert response.headers.get("Cache-Control") == "no-store"
  assert response.headers.get("Referrer-Policy") == "no-referrer"


def test_publish_confirm_redeem_after_restart(
  demo: Demo,
  database: Database,
  postgres: Postgres,
  token_keys: TokenKeys,
  caplog: pytest.LogCaptureFixture,
) -> None:
  caplog.set_level(logging.INFO, logger="talentflow")
  with ExitStack() as before_restart:
    recruiter = demo.browser(demo.app(), alias="SI_RECRUITER", stack=before_restart)
    picker = recruiter.get("/sharing/")
    assert picker.status_code == 200
    assert SAFE_LINE in picker.text
    assert 'data-source-shortlist="ssl_7f2pk4x8"' in picker.text

    form = _rendered_form(picker, "publish", REFERENCE)
    typed_key = form["operation_key"]
    invitation = _invitation(_mutate(recruiter, "publish", form))
    recruiter_session = recruiter.cookies[COURSE_COOKIE]
  token = invitation.rsplit("/", 1)[-1]
  with database.transaction(REFERENCE_SCOPE) as connection:
    row = connection.execute(
      text("""
        SELECT p.published_at, p.revision, g.issued_at, g.expires_at
        FROM sharing_publications p JOIN sharing_grants g
          ON (p.tenant_id, p.id) = (g.tenant_id, g.publication_id)
      """)
    ).one()
    assert row.revision == 1
    assert row.published_at == row.issued_at
    assert row.expires_at - row.issued_at == timedelta(hours=24)
  restarted = demo.app()
  recruiter = demo.browser(restarted)
  recruiter.cookies.set(COURSE_COOKIE, recruiter_session)
  saved = recruiter.get("/sharing/")
  assert saved.status_code == 200
  _assert_absent(contents=saved.text, forbidden=(token, 'name="invitation"', *RAW_ONLY))
  assert "Saved publications" in saved.text
  assert "Link ready" in saved.text

  guest = demo.browser(restarted)
  confirmation = guest.get(invitation)
  assert confirmation.status_code == 200
  _assert_guest_headers(confirmation)
  forms = re.findall(r"<form\b[^>]*>", confirmation.text, flags=re.IGNORECASE)
  assert len(forms) == 1
  assert re.search(r'method="post"', forms[0], flags=re.IGNORECASE)
  assert "action" not in forms[0].lower()
  _assert_absent(
    contents=confirmation.text,
    forbidden=(token, "Candidate A", SAFE_LINE, "Approved Shortlists", *RAW_ONLY),
  )
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert connection.execute(text("SELECT redeemed_at FROM sharing_grants")).scalar_one() is None

  redeemed = _confirm(guest, invitation, _nonce(confirmation))
  assert redeemed.status_code == 303
  if redeemed.headers.get("Location") != VIEW:
    pytest.fail("Redemption must redirect to the clean continuation route")
  _assert_guest_headers(redeemed)
  cookie_header = redeemed.headers["Set-Cookie"].lower()
  if not all(value in cookie_header for value in ("httponly", "samesite=strict")):
    pytest.fail("The continuation cookie is missing browser security attributes")
  if "domain=" in cookie_header:
    pytest.fail("The continuation cookie must be host-only")
  continuation = guest.cookies[COOKIE]
  for _ in range(2):
    packet = guest.get(VIEW)
    assert packet.status_code == 200
    _assert_guest_headers(packet)
    assert "Candidate A" in packet.text
    assert SAFE_LINE in packet.text
    _assert_absent(
      contents=packet.text,
      forbidden=(token, continuation, "Approved Shortlists", "Sign in", *RAW_ONLY),
    )
  fresh_guest = demo.browser(demo.app())
  fresh_guest.cookies.set(COOKIE, continuation)
  assert fresh_guest.get(VIEW).status_code == 200

  assert demo.browser(restarted).get(VIEW).status_code == 404
  assert "data-source-shortlist" not in guest.get("/sharing/").text

  app_logs = "\n".join(
    record.getMessage() for record in caplog.records if record.name.startswith("talentflow")
  )
  guest_session = verify_guest_session(token_keys.guest, continuation)
  if not isinstance(guest_session, GuestContinuation):
    pytest.fail("Issued continuation credential did not verify")
  handle = guest_session.handle
  with postgres.bypassing_rls() as connection:
    records = (
      connection.execute(
        text("""
        SELECT to_jsonb(p)::text FROM sharing_publications p
        UNION ALL SELECT to_jsonb(g)::text FROM sharing_grants g
        UNION ALL SELECT to_jsonb(o)::text FROM sharing_operations o
        UNION ALL SELECT to_jsonb(s)::text FROM sharing_read_sessions s
      """)
      )
      .scalars()
      .all()
    )
    [session] = connection.execute(
      text("""
        SELECT s.handle_hash, s.expires_at, g.redeemed_at
        FROM sharing_read_sessions s JOIN sharing_grants g
          ON (s.tenant_id, s.publication_id, s.grant_id) =
             (g.tenant_id, g.publication_id, g.id)
      """)
    ).all()
    assert session.handle_hash == hashlib.sha256(handle.encode()).hexdigest()
    assert session.expires_at - session.redeemed_at == timedelta(minutes=15)
  _assert_absent(
    contents="\n".join([app_logs, *cast(list[str], records)]),
    forbidden=(token, continuation, handle, typed_key, recruiter_session, *RAW_ONLY),
  )


def test_retry_and_changed_payload_are_durable(
  demo: Demo, postgres: Postgres, database: Database
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  form = _form(recruiter)

  second_request = demo.browser(app)
  second_request.cookies.set(COURSE_COOKIE, recruiter.cookies[COURSE_COOKIE])
  second_form = _form(second_request) | {"operation_key": form["operation_key"]}
  with ThreadPoolExecutor(max_workers=2) as pool:
    submissions = (
      pool.submit(_mutate, recruiter, "publish", form),
      pool.submit(_mutate, second_request, "publish", second_form),
    )
    responses = [submission.result() for submission in submissions]
  assert [response.status_code for response in responses] == [200, 200]
  issued = [response for response in responses if INVITATION.search(response.text)]
  assert len(issued) == 1
  first_token = _invitation(issued[0]).rsplit("/", 1)[-1]

  restarted = demo.browser(demo.app())
  restarted.cookies.update(recruiter.cookies)
  fresh_form = _form(restarted) | {"operation_key": form["operation_key"]}
  replay = _mutate(restarted, "publish", fresh_form)
  assert replay.status_code == 200
  _assert_absent(contents=replay.text, forbidden=(first_token, 'name="invitation"'))
  assert _mutate(restarted, "publish", fresh_form | {"source": OTHER_PACKET}).status_code == 409
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1, 1, 0)
  with postgres.app_without_scope() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (0, 0, 0, 0)


def test_publish_requires_verified_role_pod_and_current_approval(
  demo: Demo, postgres: Postgres
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  form = _form(recruiter)
  credentialless = demo.browser(app)
  assert _mutate(credentialless, "publish", form).status_code == 401

  reviewer = demo.browser(app, alias="CB_REVIEWER_A")
  assert _mutate(reviewer, "publish", form).status_code == 403
  other_pod = demo.browser(app, alias="SI_RECRUITER_OTHER_POD")
  for browser in (
    other_pod,
    demo.browser(app, alias="SI_NO_POD"),
    demo.browser(app, alias="CB_T2"),
  ):
    # Actor forms share an origin/CSRF binding with the sign-out form.
    scoped_form = form | {"csrf": _nonce(browser.get("/sign-out"))}
    assert _mutate(browser, "publish", scoped_form).status_code == 404

  for unavailable in ("ssl_8q2vt7m4", "ssl_2t7jc4h9", OTHER_POD, CARBON):
    assert _mutate(recruiter, "publish", form | {"source": unavailable}).status_code == 404
  assert _mutate(recruiter, "publish", form | {"revision": "2"}).status_code == 404
  assert _mutate(recruiter, "publish", form | {"csrf": ""}).status_code == 403
  assert (
    _mutate(recruiter, "publish", form, headers={"Origin": "http://elsewhere.invalid"}).status_code
    == 403
  )
  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (0, 0, 0, 0)

  _invitation(_mutate(recruiter, "publish", form))
  other_invitation = _invitation(_mutate(other_pod, "publish", _form(other_pod, source=OTHER_POD)))
  guest = demo.browser(app)
  assert _exchange(guest, other_invitation).status_code == 303
  assert guest.get(VIEW).status_code == 200


@pytest.mark.parametrize("alias", ["CB_T2", "SI_RECRUITER_OTHER_POD"])
def test_publication_management_rejects_foreign_scope_without_changes(
  demo: Demo, database: Database, postgres: Postgres, token_keys: TokenKeys, alias: str
) -> None:
  app = demo.app()
  authorized = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(authorized, "publish", _form(authorized)))
  published = _reviewer(invitation, token_keys)
  approve_fixture_replacement(database)
  guest = demo.browser(app)
  assert _exchange(guest, invitation).status_code == 303

  other = demo.browser(app, alias=alias)
  picker = other.get("/sharing/")
  for action in ("reissue", "replace", "revoke", "withdraw"):
    form = {
      "csrf": _nonce(picker),
      "operation_key": uuid4().hex,
      "source": REFERENCE,
      "revision": "2" if action == "replace" else "1",
      "prior_publication": published.scope.shortlist.value,
    }
    if action == "revoke":
      form["grant"] = published.link.value
    response = _mutate(other, action, form)
    assert response.status_code == 404, action
    _assert_absent(contents=response.text, forbidden=(SAFE_LINE, 'name="invitation"'))

  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1, 1, 1)
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert (
      connection.execute(text("SELECT replaced_at FROM sharing_publications")).scalar_one() is None
    )
    assert connection.execute(text("SELECT revoked_at FROM sharing_grants")).scalar_one() is None
    assert (
      connection.execute(
        text("""
        SELECT withdrawn_at FROM approved_shortlist_revisions
        WHERE source_shortlist_id = :source AND revision = 1
      """),
        {"source": REFERENCE},
      ).scalar_one()
      is None
    )
  assert guest.get(VIEW).status_code == 200


def test_reissue_revoke_and_replace_stop_existing_guest_sessions(
  demo: Demo, database: Database, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")

  first = _invitation(_mutate(recruiter, "publish", _form(recruiter)))
  published = _reviewer(first, token_keys).scope.shortlist.value
  first_guest = demo.browser(app)
  assert _exchange(first_guest, first).status_code == 303

  form = _form(recruiter) | {"prior_publication": published}
  second = _invitation(_mutate(recruiter, "reissue", form))
  second_claims = _reviewer(second, token_keys)
  assert second_claims.scope.shortlist.value == published
  assert second_claims.link != _reviewer(first, token_keys).link
  retry = _mutate(recruiter, "reissue", form)
  assert retry.status_code == 200
  _assert_absent(contents=retry.text, forbidden=('name="invitation"',))
  assert first_guest.get(VIEW).status_code == 404
  assert _exchange(demo.browser(app), first).status_code == 404
  second_guest = demo.browser(app)
  assert _exchange(second_guest, second).status_code == 303

  assert (
    _mutate(
      recruiter, "replace", _form(recruiter, revision=2) | {"prior_publication": published}
    ).status_code
    == 404
  )
  assert second_guest.get(VIEW).status_code == 200
  approve_fixture_replacement(database)
  replacement = _invitation(
    _mutate(recruiter, "replace", _form(recruiter, revision=2) | {"prior_publication": published})
  )
  third_claims = _reviewer(replacement, token_keys)
  assert third_claims.scope.shortlist.value != published
  retired = _form(recruiter) | {"prior_publication": published}
  assert _mutate(recruiter, "reissue", retired).status_code == 404
  assert second_guest.get(VIEW).status_code == 404
  assert _exchange(demo.browser(app), second).status_code == 404
  third_guest = demo.browser(app)
  assert _exchange(third_guest, replacement).status_code == 303
  packet = third_guest.get(VIEW)
  assert packet.status_code == 200
  assert "Revision two rehearsal" in packet.text

  revocation = _form(recruiter, revision=2) | {
    "prior_publication": third_claims.scope.shortlist.value,
    "grant": third_claims.link.value,
  }
  assert _mutate(recruiter, "revoke", revocation).status_code == 200
  assert _mutate(recruiter, "revoke", revocation).status_code == 200
  assert third_guest.get(VIEW).status_code == 404
  assert _exchange(demo.browser(app), replacement).status_code == 404
  with database.transaction(REFERENCE_SCOPE) as connection:
    histories = connection.execute(
      text("""
        SELECT p.revision, count(g.id) AS grants, count(g.revoked_at) AS revoked
        FROM sharing_publications p JOIN sharing_grants g
          ON (p.tenant_id, p.id) = (g.tenant_id, g.publication_id)
        GROUP BY p.revision ORDER BY p.revision
      """)
    ).all()
    assert [tuple(row) for row in histories] == [(1, 2, 2), (2, 1, 1)]


def test_withdrawal_disables_active_session_and_future_release(
  demo: Demo, postgres: Postgres, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form(recruiter, source=WITHDRAWAL)))
  publication = _reviewer(invitation, token_keys).scope.shortlist.value
  guest = demo.browser(app)
  assert _exchange(guest, invitation).status_code == 303
  assert guest.get(VIEW).status_code == 200

  form = _form(recruiter, source=WITHDRAWAL) | {"prior_publication": publication}
  assert _mutate(recruiter, "withdraw", form).status_code == 200
  assert _mutate(recruiter, "withdraw", form).status_code == 200
  assert guest.get(VIEW).status_code == 404
  assert _exchange(demo.browser(app), invitation).status_code == 404
  assert 'data-source-shortlist="ssl_9q4pn2s5"' not in recruiter.get("/sharing/").text
  assert _mutate(recruiter, "publish", _form(recruiter, source=WITHDRAWAL)).status_code == 404
  withdrawn = _form(recruiter, source=WITHDRAWAL) | {"prior_publication": publication}
  assert _mutate(recruiter, "reissue", withdrawn).status_code == 404
  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1, 2, 1)


def test_higher_approval_can_replace_a_withdrawn_publication(
  demo: Demo, database: Database, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  initial = _invitation(_mutate(recruiter, "publish", _form(recruiter)))
  original_publication = _reviewer(initial, token_keys).scope.shortlist.value
  withdrawal = _form(recruiter) | {"prior_publication": original_publication}
  assert _mutate(recruiter, "withdraw", withdrawal).status_code == 200

  approve_fixture_replacement(database)
  picker = recruiter.get("/sharing/")
  replacement = _rendered_form(picker, "replace", REFERENCE, revision=2)
  assert replacement["prior_publication"] == original_publication
  invitation = _invitation(_mutate(recruiter, "replace", replacement))
  assert _reviewer(invitation, token_keys).scope.shortlist.value != original_publication
  guest = demo.browser(app)
  assert _exchange(guest, invitation).status_code == 303
  packet = guest.get(VIEW)
  assert packet.status_code == 200
  assert "Revision two rehearsal" in packet.text


def test_carbon_stage05_only_control_can_open_its_own_packet(
  demo: Demo, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="CB_T2")
  invitation = _invitation(_mutate(recruiter, "publish", _form(recruiter, source=CARBON)))
  claim = _reviewer(invitation, token_keys)
  assert claim.scope.tenant.value == "ten_carbon_bank"
  guest = demo.browser(app)
  assert _exchange(guest, invitation).status_code == 303
  packet = guest.get(VIEW)
  assert packet.status_code == 200
  assert "Carbon panel access control" in packet.text
  _assert_absent(
    contents=packet.text,
    forbidden=("cand_6j8pz5m4", "req_7w3vk2r9", "Approved Shortlists", *RAW_ONLY),
  )
  assert _mutate(guest, "publish", _form(recruiter, source=CARBON)).status_code == 401


def _guest_path(token: str) -> str:
  return f"/guest/sharing/{token}"


def test_confirmation_is_safe_and_only_exact_grant_can_be_redeemed(
  demo: Demo, token_keys: TokenKeys, database: Database
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form(recruiter)))
  second = _invitation(_mutate(recruiter, "publish", _form(recruiter, source=OTHER_PACKET)))
  target = _reviewer(invitation, token_keys)
  wrong_packet = _reviewer(second, token_keys).scope

  now = datetime.now(UTC)
  expired = sign_claims(
    token_keys.guest,
    {
      "iss": ISSUER,
      "aud": GUEST_AUDIENCE,
      "tenant_id": target.scope.tenant.value,
      "shortlist_id": target.scope.shortlist.value,
      "jti": target.link.value,
      "iat": int((now - timedelta(minutes=5)).timestamp()),
      "exp": int((now - timedelta(minutes=2)).timestamp()),
    },
  )
  guest = demo.browser(app)
  expected_confirmation = _confirm_form(guest, invitation)
  nonce = _nonce(expected_confirmation)
  for synthetic, status in (
    ("not-an-invitation", 404),
    (expired, 410),
    (sign_guest(token_keys.guest, target.link, wrong_packet), 404),
    (
      sign_guest(
        token_keys.guest, target.link, ShortlistScope(CARBON_BANK, target.scope.shortlist)
      ),
      404,
    ),
    (
      sign_guest(token_keys.guest, GuestReviewLinkId("grl_unknown"), target.scope),
      404,
    ),
  ):
    path = _guest_path(synthetic)
    confirmation = _confirm_form(guest, path)
    if CSRF.sub("", confirmation.text) != CSRF.sub("", expected_confirmation.text):
      pytest.fail("Unverified confirmation disclosed the invitation state")
    refused = _confirm(guest, path, _nonce(confirmation))
    assert refused.status_code == status
    _assert_guest_headers(refused)
    _assert_absent(contents=refused.text, forbidden=(synthetic, "Candidate A", SAFE_LINE))

  for headers, submitted in (
    ({}, nonce),
    ({"Origin": "null"}, nonce),
    ({"Origin": "http://elsewhere.invalid"}, nonce),
    ({"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}, nonce),
    (FORM_HEADERS | {"Host": "localhost:8090"}, nonce),
    (FORM_HEADERS, ""),
  ):
    refused = _confirm(guest, invitation, submitted, headers=headers)
    assert refused.status_code == 403
    _assert_guest_headers(refused)
  other = demo.browser(app)
  assert _confirm(other, invitation, nonce).status_code == 403
  with TestClient(app, base_url=ORIGIN, client=("192.0.2.10", 40001)) as remote:
    remote.cookies.update(guest.cookies)
    refused = _confirm(remote, invitation, nonce)
    assert refused.status_code == 403
    _assert_guest_headers(refused)
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert (
      connection.execute(
        text("SELECT count(*) FROM sharing_grants WHERE redeemed_at IS NOT NULL")
      ).scalar_one()
      == 0
    )

  assert _exchange(guest, invitation).status_code == 303
  assert guest.get(VIEW).status_code == 200
  other.cookies.set(COOKIE, invitation.rsplit("/", 1)[-1])
  assert other.get(VIEW).status_code == 404
  assert _exchange(other, _guest_path(guest.cookies[COOKIE])).status_code == 404
  assert _exchange(other, invitation).status_code == 404


def test_expired_signed_continuation_cannot_read_a_still_active_session(
  demo: Demo, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form(recruiter)))
  guest = demo.browser(app)
  assert _exchange(guest, invitation).status_code == 303
  assert guest.get(VIEW).status_code == 200

  session = verify_guest_session(token_keys.guest, guest.cookies[COOKIE])
  if not isinstance(session, GuestContinuation):
    pytest.fail("The active test session did not verify")
  now = datetime.now(UTC)
  expired = sign_guest_session(
    token_keys.guest,
    session,
    issued_at=now - timedelta(minutes=5),
    expires_at=now - timedelta(minutes=2),
  )
  expired_browser = demo.browser(app)
  expired_browser.cookies.set(COOKIE, expired)
  response = expired_browser.get(VIEW)
  assert response.status_code == 410
  _assert_guest_headers(response)
  _assert_absent(
    contents=response.text, forbidden=(expired, session.handle, "Candidate A", SAFE_LINE)
  )

  # The original credential still reads the same durable session and grant.
  assert guest.get(VIEW).status_code == 200


def test_concurrent_confirmation_spends_exactly_one_grant_and_creates_one_session(
  demo: Demo, postgres: Postgres
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form(recruiter)))
  guests = (demo.browser(app), demo.browser(app))
  nonces = [_nonce(_confirm_form(guest, invitation)) for guest in guests]
  with ThreadPoolExecutor(max_workers=2) as pool:
    attempts = [
      pool.submit(_confirm, guest, invitation, nonce)
      for guest, nonce in zip(guests, nonces, strict=True)
    ]
    outcomes = [attempt.result().status_code for attempt in attempts]
  assert sorted(outcomes) == [303, 404]
  assert [guest.get(VIEW).status_code for guest in guests] == [
    200 if outcome == 303 else 404 for outcome in outcomes
  ]
  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1, 1, 1)


@pytest.mark.parametrize("past_grant", [True, False])
def test_durable_grant_clock_controls_exchange_and_caps_the_session(
  demo: Demo,
  database: Database,
  postgres: Postgres,
  token_keys: TokenKeys,
  past_grant: bool,
) -> None:
  scope = ShortlistScope(REFERENCE_SCOPE.tenant, ShortlistId("shl_grant_clock"))
  grant = GuestReviewLinkId("grl_grant_clock")
  with database.transaction(REFERENCE_SCOPE) as connection:
    now = cast(datetime, connection.execute(text("SELECT CURRENT_TIMESTAMP")).scalar_one())
    issued = now - timedelta(minutes=5)
    expiry = now + timedelta(minutes=-2 if past_grant else 3)
    approved = BoundApprovedShortlists(connection).get_for_release(SourceShortlistId(REFERENCE), 1)
    assert approved is not None
    store = BoundSharingStore(connection)
    store.add_publication(
      approved, scope.shortlist, actor=ActorId("act_2c7hn5q8"), published_at=issued
    )
    store.add_grant(scope.tenant, scope.shortlist, grant, issued_at=issued, expires_at=expiry)

  # The known test credential is still within its signed lifetime in both trials.
  invitation = _guest_path(sign_guest(token_keys.guest, grant, scope))
  guest = demo.browser(demo.app())
  result = _exchange(guest, invitation)
  with postgres.bypassing_rls() as connection:
    stored_expiries = (
      connection.execute(text("SELECT expires_at FROM sharing_read_sessions")).scalars().all()
    )
    if past_grant:
      assert result.status_code == 410
      assert stored_expiries == []
      assert connection.execute(text("SELECT redeemed_at FROM sharing_grants")).scalar_one() is None
      return

    assert result.status_code == 303
    assert stored_expiries == [expiry]
    assert guest.get(VIEW).status_code == 200
    connection.execute(
      text("UPDATE sharing_read_sessions SET expires_at = CURRENT_TIMESTAMP - interval '2 minutes'")
    )
  refused = guest.get(VIEW)
  assert refused.status_code == 404
  _assert_guest_headers(refused)
  _assert_absent(contents=refused.text, forbidden=("Candidate A", SAFE_LINE))
