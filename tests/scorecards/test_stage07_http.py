"""Stage 07 through signed course sessions and the non-owner application database."""

import html
import json
import re
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from psycopg.errors import InsufficientPrivilege
from pydantic import SecretStr
from seed_stage07 import install_stage07
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from support import APP_LOGIN, CARBON_BANK, SILICO, Postgres, TokenKeys

from talentflow.__main__ import build_app
from talentflow.adapters.http.course_security import COURSE_COOKIE
from talentflow.adapters.http.sharing.guest_review import SESSION_COOKIE, VIEW
from talentflow.adapters.identity.course import DEMO_ACTORS
from talentflow.adapters.identity.tokens import GuestContinuation, verify_guest_session
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists.seed import CARBON_SCOPE, seed_stage05
from talentflow.config import Settings

PORT = 18407
ORIGIN = f"http://127.0.0.1:{PORT}"
LOOPBACK = ("127.0.0.1", 40107)
FORM_HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
PANEL = "/scorecards/pan_3c6vz8k2"
RESULTS = f"{PANEL}/results"
SUBMIT = f"{PANEL}/submit"
DEBRIEF = f"{PANEL}/debrief"

A_ANSWERS = {
  "rubric_revision": "1",
  "evidence_rating": "5",
  "evidence_reason": "Described the check and corroborating output.",
  "risk_rating": "2",
  "risk_reason": "Named a possible risk with no mitigation.",
}
B_ANSWERS = {
  "rubric_revision": "1",
  "evidence_rating": "3",
  "evidence_reason": "Gave one concrete example.",
  "risk_rating": "5",
  "risk_reason": "Named a mitigation and a follow-up check.",
}
DEBRIEF_FIELDS = {
  "decision": "advance_for_next_internal_review",
  "reason": "Both rubric responses reviewed. Confirm the risk mitigation at the next discussion.",
}
A_REASONS = (A_ANSWERS["evidence_reason"], A_ANSWERS["risk_reason"])
B_REASONS = (B_ANSWERS["evidence_reason"], B_ANSWERS["risk_reason"])
CSRF = re.compile(r'name="csrf" value="([^"]+)"')
INVITATION = re.compile(r'<input\b[^>]*name="invitation"[^>]*\bvalue="([^"]+)"')


@dataclass(frozen=True)
class Demo:
  settings: Settings
  key_path: Path

  def app(self) -> FastAPI:
    return build_app(self.settings, local_keys=self.key_path)

  def browser(self, app: FastAPI, stack: ExitStack, alias: str | None = None) -> TestClient:
    browser = stack.enter_context(TestClient(app, base_url=ORIGIN, client=LOOPBACK))
    if alias is not None:
      credentials = cast(
        "dict[str, str]", json.loads((self.key_path / "course-credentials.json").read_text())
      )
      response = _post(
        browser,
        "/sign-in",
        {"credential": credentials[alias], "csrf": _nonce(browser.get("/sign-in"))},
      )
      assert response.status_code == 303
    return browser


@pytest.fixture
def demo(postgres: Postgres, token_keys: TokenKeys, tmp_path: Path) -> Demo:
  install_stage07(postgres.owner_url)
  for family, key in (("recruiter", token_keys.recruiter), ("guest", token_keys.guest)):
    path = tmp_path / f"{family}.pem"
    path.write_bytes(key.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    path.chmod(0o600)
  return Demo(
    Settings(
      local_demo_mode=True,
      host="127.0.0.1",
      port=PORT,
      recruiter_token_keys=token_keys.recruiter.key_set(),
      guest_token_keys=token_keys.guest.key_set(),
      guest_signing_key_path=tmp_path / "guest.pem",
      database_url=SecretStr(postgres.app_url),
    ),
    tmp_path,
  )


@pytest.fixture
def browsers(demo: Demo) -> Iterator[tuple[FastAPI, ExitStack]]:
  with ExitStack() as stack:
    yield demo.app(), stack


def _nonce(response: Response) -> str:
  match = CSRF.search(response.text)
  if response.status_code != 200 or match is None:
    pytest.fail("Expected a session-bound form", pytrace=False)
  return html.unescape(match[1])


def _post(browser: TestClient, path: str, data: dict[str, str]) -> Response:
  return browser.post(path, headers=FORM_HEADERS, data=data, follow_redirects=False)


def _submit(browser: TestClient, answers: dict[str, str], *, nonce_path: str = PANEL) -> Response:
  return _post(browser, SUBMIT, answers | {"csrf": _nonce(browser.get(nonce_path))})


def _publish_and_open_control(
  issuer: TestClient, guest: TestClient, *, source: str, marker: str
) -> None:
  published = _post(
    issuer,
    "/sharing/publish",
    {
      "csrf": _nonce(issuer.get("/sharing/")),
      "operation_key": uuid4().hex,
      "source": source,
      "revision": "1",
    },
  )
  invitation = INVITATION.search(published.text)
  if published.status_code != 200 or invitation is None:
    pytest.fail("Expected publication of the Stage 05 control", pytrace=False)
  url = urlsplit(html.unescape(invitation[1]))
  if f"{url.scheme}://{url.netloc}" != ORIGIN or not url.path.startswith("/guest/sharing/"):
    pytest.fail("Expected a loopback Stage 05 invitation", pytrace=False)
  try:
    confirmation = guest.get(url.path)
    exchanged = guest.post(
      url.path,
      headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"},
      data={"csrf": _nonce(confirmation)},
      follow_redirects=False,
    )
  except Exception:
    pytest.fail("Stage 05 invitation request failed", pytrace=False)
  assert exchanged.status_code == 303
  if exchanged.headers.get("Location") != VIEW:
    pytest.fail("Expected a token-free Stage 05 continuation", pytrace=False)
  packet = guest.get(VIEW)
  assert packet.status_code == 200
  assert marker in packet.text


def test_blind_scorecards_reveal_and_debrief_survive_listener_restart(demo: Demo) -> None:
  with ExitStack() as stack:
    app = demo.app()
    a = demo.browser(app, stack, "CB_REVIEWER_A")
    b = demo.browser(app, stack, "CB_REVIEWER_B")
    recruiter = demo.browser(app, stack, "CB_DEBRIEF")
    assert PANEL in a.get("/scorecards/").text
    first_page = a.get(PANEL)
    assert first_page.status_code == 200
    assert first_page.headers["Cache-Control"] == "no-store"
    assert first_page.headers["Referrer-Policy"] == "same-origin"
    assert "req_7w3vk2r9" in first_page.text
    assert "Candidate A" in first_page.text
    assert "Interview dossier" in first_page.text
    assert "Explains supporting evidence" in first_page.text
    assert "Risk, mitigation and follow-up check" in first_page.text
    assert "0 of 2 scorecards submitted" in first_page.text
    assert a.get(RESULTS).status_code == 404

    invalid = _submit(a, A_ANSWERS | {"evidence_rating": "6"})
    assert invalid.status_code == 422
    assert A_ANSWERS["evidence_reason"] not in invalid.text
    wrong_revision = _submit(a, A_ANSWERS | {"rubric_revision": "2"})
    assert wrong_revision.status_code == 409
    assert "0 of 2 scorecards submitted" in a.get(PANEL).text

    first_save = _submit(a, A_ANSWERS)
    assert first_save.status_code == 303
    assert first_save.headers["location"] == PANEL
    own = a.get(PANEL)
    assert "Your submitted scorecard" in own.text
    assert "Example and corroborating check" in own.text
    assert "Risk, mitigation and follow-up check" in own.text
    assert "1 of 2 scorecards submitted" in own.text
    assert all(reason in own.text for reason in A_REASONS)
    assert _submit(a, A_ANSWERS, nonce_path="/sign-out").status_code == 303
    changed = A_ANSWERS | {"risk_rating": "3"}
    assert _submit(a, changed, nonce_path="/sign-out").status_code == 409

    for observer in (b, recruiter):
      waiting = observer.get(PANEL)
      assert waiting.status_code == 200
      assert "1 of 2 scorecards submitted" in waiting.text
      assert not any(reason in waiting.text for reason in A_REASONS)
      assert observer.get(RESULTS).status_code == 404
    early = DEBRIEF_FIELDS | {"csrf": _nonce(recruiter.get("/sign-out"))}
    assert _post(recruiter, DEBRIEF, early).status_code == 404

    assert _submit(b, B_ANSWERS).status_code == 303
    reviewer_debrief = DEBRIEF_FIELDS | {"csrf": _nonce(a.get("/sign-out"))}
    assert _post(a, DEBRIEF, reviewer_debrief).status_code == 403
    for viewer in (a, b, recruiter):
      result = viewer.get(RESULTS)
      assert result.status_code == 200
      assert result.headers["Cache-Control"] == "no-store"
      assert all(reason in result.text for reason in (*A_REASONS, *B_REASONS))
    debrief_page = recruiter.get(RESULTS)
    assert debrief_page.headers["Cache-Control"] == "no-store"
    assert debrief_page.headers["Referrer-Policy"] == "same-origin"
    debrief_form = DEBRIEF_FIELDS | {"csrf": _nonce(debrief_page)}
    assert _post(recruiter, DEBRIEF, debrief_form).status_code == 303
    assert _post(recruiter, DEBRIEF, debrief_form).status_code == 303
    assert (
      _post(recruiter, DEBRIEF, debrief_form | {"decision": "do_not_advance"}).status_code == 409
    )
    recruiter_result = recruiter.get(RESULTS).text
    reviewer_result = a.get(RESULTS).text
    assert "Advance for next internal review" in recruiter_result
    assert DEBRIEF_FIELDS["reason"] in recruiter_result
    assert DEBRIEF_FIELDS["reason"] not in reviewer_result
    a_session, recruiter_session = a.cookies[COURSE_COOKIE], recruiter.cookies[COURSE_COOKIE]

  with ExitStack() as stack:
    restarted = demo.app()
    reviewer = demo.browser(restarted, stack)
    reviewer.cookies.set(COURSE_COOKIE, a_session)
    recruiter = demo.browser(restarted, stack)
    recruiter.cookies.set(COURSE_COOKIE, recruiter_session)
    assert reviewer.get(RESULTS).text == reviewer_result
    assert recruiter.get(RESULTS).text == recruiter_result
    assert _submit(reviewer, A_ANSWERS, nonce_path="/sign-out").status_code == 303
    assert _submit(reviewer, changed, nonce_path="/sign-out").status_code == 409
    fresh_debrief = DEBRIEF_FIELDS | {"csrf": _nonce(recruiter.get("/sign-out"))}
    assert _post(recruiter, DEBRIEF, fresh_debrief).status_code == 303
    assert recruiter.get(RESULTS).text == recruiter_result


def test_working_same_tenant_stage05_guest_and_unassigned_actors_cannot_access_panel(
  demo: Demo,
  browsers: tuple[FastAPI, ExitStack],
  postgres: Postgres,
  database: Database,
  token_keys: TokenKeys,
) -> None:
  app, stack = browsers
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
        INSERT INTO client_pods (id, tenant_id, name)
        VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod'),
               ('pod_8v6n', 'ten_silico', 'Comparison Pod')
      """)
    )
  seed_stage05(database)
  issuer = demo.browser(app, stack, "CB_T2")
  guest = demo.browser(app, stack)
  _publish_and_open_control(
    issuer, guest, source="ssl_5d8mr3h7", marker="Carbon panel access control"
  )
  silico_issuer = demo.browser(app, stack, "SI_RECRUITER")
  silico_guest = demo.browser(app, stack)
  _publish_and_open_control(
    silico_issuer, silico_guest, source="ssl_7f2pk4x8", marker="audit trail reconciliation"
  )
  stage05 = verify_guest_session(token_keys.guest, guest.cookies.get(SESSION_COOKIE) or "")
  if not isinstance(stage05, GuestContinuation):
    pytest.fail("Expected a valid guest continuation", pytrace=False)
  assert stage05.scope.tenant == CARBON_BANK
  silico = verify_guest_session(token_keys.guest, silico_guest.cookies.get(SESSION_COOKIE) or "")
  if not isinstance(silico, GuestContinuation):
    pytest.fail("Expected a valid Silico guest continuation", pytrace=False)
  assert silico.scope.tenant == SILICO
  with database.transaction(CARBON_SCOPE) as connection:
    assert tuple(
      connection.execute(
        text("""
          SELECT r.requisition_id, r.candidates->0->>'candidate_id'
          FROM approved_shortlist_revisions AS r
          JOIN sharing_publications AS p
            USING (tenant_id, source_shortlist_id, revision)
          WHERE p.id = :publication AND r.tenant_id = :tenant
        """),
        {"publication": stage05.scope.shortlist.value, "tenant": stage05.scope.tenant.value},
      ).one()
    ) == ("req_7w3vk2r9", "cand_6j8pz5m4")

  a = demo.browser(app, stack, "CB_REVIEWER_A")
  b = demo.browser(app, stack, "CB_REVIEWER_B")
  assert _submit(a, A_ANSWERS).status_code == 303
  assert _submit(b, B_ANSWERS).status_code == 303
  assert a.get(RESULTS).status_code == 200

  unassigned = demo.browser(app, stack, "CB_UNASSIGNED")
  generic_recruiter = demo.browser(app, stack, "CB_T3")
  for denied, expected in (
    (unassigned, 404),
    (generic_recruiter, 404),
    (guest, 401),
    (silico_guest, 401),
  ):
    for read in (PANEL, RESULTS):
      refused = denied.get(read)
      assert refused.status_code == expected
      assert not any(reason in refused.text for reason in (*A_REASONS, *B_REASONS))

  assert _submit(unassigned, A_ANSWERS, nonce_path="/sign-out").status_code == 404
  assert _submit(generic_recruiter, A_ANSWERS, nonce_path="/sign-out").status_code == 403
  no_actor_debrief = DEBRIEF_FIELDS | {"csrf": _nonce(generic_recruiter.get("/sign-out"))}
  assert _post(generic_recruiter, DEBRIEF, no_actor_debrief).status_code == 404
  assert _post(guest, SUBMIT, A_ANSWERS).status_code == 401
  assert _post(guest, DEBRIEF, DEBRIEF_FIELDS).status_code == 401
  assert _post(silico_guest, SUBMIT, A_ANSWERS).status_code == 401
  packet = guest.get(VIEW)
  assert packet.status_code == 200
  assert "Carbon panel access control" in packet.text

  with database.transaction(stage05.scope) as connection:
    assert connection.execute(text("SELECT current_user")).scalar_one() == APP_LOGIN
    assert tuple(
      connection.execute(text("SELECT app.actor_id(), app.debrief_actor_id()")).one()
    ) == (None, None)
    assert tuple(
      connection.execute(
        text("""
          SELECT (SELECT count(*) FROM sharing_publications),
                 (SELECT count(*) FROM scorecard_panels),
                 (SELECT count(*) FROM scorecard_panels WHERE revealed_at IS NOT NULL),
                 (SELECT count(*) FROM scorecard_submissions),
                 (SELECT count(*) FROM scorecard_debriefs)
        """)
      ).one()
    ) == (1, 0, 0, 0, 0)
  for guest_write in (
    text("""
      INSERT INTO scorecard_submissions (
        tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id, id,
        evidence_rating, evidence_reason, risk_rating, risk_reason
      ) VALUES (
        'ten_carbon_bank', 'pan_3c6vz8k2', 'cand_6j8pz5m4', 'rub_7c4zk9q2', 1, 'act_3r8xn2q6',
        'scd_guest_control', 3, 'Synthetic evidence', 3, 'Synthetic operational risk'
      )
    """),
    text("""
      UPDATE scorecard_panels SET revealed_at = clock_timestamp() WHERE id = 'pan_3c6vz8k2'
    """),
  ):
    with pytest.raises(DBAPIError) as denied, database.transaction(stage05.scope) as connection:
      connection.execute(guest_write)
    assert isinstance(denied.value.orig, InsufficientPrivilege)
  with database.transaction(DEMO_ACTORS["CB_REVIEWER_A"].scope) as connection:
    panel = connection.execute(
      text("""
        SELECT requisition_id, candidate_id, submitted_count, revealed_at
        FROM scorecard_panels WHERE id = 'pan_3c6vz8k2'
      """)
    ).one()
    assert tuple(panel[:3]) == ("req_7w3vk2r9", "cand_6j8pz5m4", 2)
    assert panel.revealed_at is not None
    assert connection.execute(text("SELECT count(*) FROM scorecard_submissions")).scalar_one() == 2
