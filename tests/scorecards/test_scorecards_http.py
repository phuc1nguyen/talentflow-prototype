"""Blind Panels through the HTTP app, the guest token and a real application-role database."""

import html
import re
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import text
from support import (
  ACTORS,
  RUBRIC_CRITERIA,
  Postgres,
  TokenKeys,
  app_settings,
  recruiter_token,
  seed_rubrics,
  sign_in,
)

from talentflow.__main__ import build_app
from talentflow.adapters.identity.tokens import (
  GUEST_AUDIENCE,
  ISSUER,
  sign_claims,
  sign_guest,
  sign_recruiter,
)
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists.seed import seed_stage05
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.config import Settings
from talentflow.core.identity import Recruiter
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

ORIGIN = "http://127.0.0.1:8090"
FORM_HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
CANDIDATE = "ssl_7f2pk4x8|1|cand_9v3bn8h6"
SAFE_LINE = "Đối soát nhật ký / audit trail reconciliation"
RAW_ONLY = ("Đắc Vân Lam", "Dac Van Lam", "cv-marker@bp02.invalid", "Kiteglass Sample Works")
REVIEWERS = "Risk lead\nHiring manager"
OPERATION_KEY = re.compile(r'name="operation_key" value="([0-9a-f]{32})"')
LINK = re.compile(r'name="invitation" type="text" value="([^"]+)"')
COLLEAGUE = ActorId("act_3h8kq2w5")


@dataclass
class Demo:
  settings: Settings
  keys: TokenKeys
  stack: ExitStack

  def __post_init__(self) -> None:
    self.app: FastAPI = build_app(self.settings, MemorySink())

  def browser(self, alias: str | None = None, *, token: str | None = None) -> TestClient:
    browser = self.stack.enter_context(TestClient(self.app, base_url=ORIGIN))
    if alias is not None:
      sign_in(browser, recruiter_token(self.keys, alias))
    if token is not None:
      sign_in(browser, token)
    return browser

  def colleague(self) -> TestClient:
    """Another Recruiter with the owner's exact reach, who did not create the Panel."""
    scope = ACTORS["SI_RECRUITER"].scope
    token = sign_recruiter(
      self.keys.recruiter, Recruiter(COLLEAGUE, scope), lifetime=timedelta(hours=1)
    )
    return self.browser(token=token)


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
  seed_rubrics(postgres)
  with ExitStack() as stack:
    yield Demo(app_settings(postgres, token_keys, tmp_path), token_keys, stack)


def _create(recruiter: TestClient, reviewers: str = REVIEWERS) -> Response:
  form = recruiter.get("/scorecards/new")
  assert form.status_code == 200
  key = OPERATION_KEY.search(form.text)
  assert key is not None
  data = {"operation_key": key[1], "candidate": CANDIDATE, "reviewers": reviewers}
  return recruiter.post("/scorecards/", data=data, headers=FORM_HEADERS, follow_redirects=False)


@dataclass(frozen=True)
class Panel:
  path: str
  links: dict[str, str]


def _links(page: Response) -> dict[str, str]:
  labels = re.findall(r'<label for="link-\d+">([^<]+)</label>', page.text)
  links = [html.unescape(link).removeprefix(ORIGIN) for link in LINK.findall(page.text)]
  return dict(zip(labels, links, strict=True))


def _new_panel(recruiter: TestClient) -> Panel:
  created = _create(recruiter)
  assert created.status_code == 303
  path = created.headers["location"]
  page = recruiter.get(path)
  assert '<button type="button" class="secondary" data-copy="link-1">Copy</button>' in page.text
  return Panel(path, _links(page))


def _rate(value: int, reason: str) -> dict[str, str]:
  form = {"rubric_revision": "1"}
  for criterion in RUBRIC_CRITERIA:
    form[f"rating-{criterion['key']}"] = str(value)
    form[f"reason-{criterion['key']}"] = reason
  return form


def _submit(guest: TestClient, link: str, value: int, reason: str) -> Response:
  return guest.post(link, data=_rate(value, reason), follow_redirects=False)


def _assert_guest_page(response: Response, status: int) -> None:
  assert response.status_code == status
  assert response.headers.get("Cache-Control") == "no-store"
  assert response.headers.get("Referrer-Policy") == "no-referrer"
  assert "rail-nav" not in response.text


def _debrief(
  browser: TestClient, panel: Panel, decision: str, reason: str, supersedes: str = ""
) -> Response:
  data = {"decision": decision, "reason": reason, "supersedes": supersedes}
  return browser.post(
    f"{panel.path}/debrief", data=data, headers=FORM_HEADERS, follow_redirects=False
  )


def test_a_reviewer_scores_blind_and_only_the_owner_sees_the_revealed_scorecards(
  demo: Demo,
) -> None:
  owner = demo.browser("SI_RECRUITER")
  panel = _new_panel(owner)
  assert set(panel.links) == {"Risk lead", "Hiring manager"}
  assert _links(owner.get(panel.path)) == panel.links
  assert "Reviewer links" not in demo.colleague().get(panel.path).text
  risk, hiring = demo.browser(), demo.browser()

  assert _submit(hiring, panel.links["Hiring manager"], 2, "Peer reason marker").status_code == 303
  opened = risk.get(panel.links["Risk lead"])
  _assert_guest_page(opened, 200)
  assert SAFE_LINE in opened.text
  shown = html.unescape(opened.text)
  assert all(anchor in shown for criterion in RUBRIC_CRITERIA for anchor in criterion["anchors"])
  assert not any(
    hidden in opened.text for hidden in ("Peer reason marker", "Hiring manager", *RAW_ONLY)
  )
  collecting = owner.get(panel.path)
  assert "Peer reason marker" not in collecting.text
  assert "Waiting" in collecting.text and "Submitted" in collecting.text

  submitted = _submit(risk, panel.links["Risk lead"], 4, "Own reason marker")
  assert submitted.status_code == 303
  assert submitted.headers["location"].endswith(panel.links["Risk lead"])
  own = risk.get(panel.links["Risk lead"])
  _assert_guest_page(own, 200)
  assert "Own reason marker" in own.text and "Peer reason marker" not in own.text
  assert 'type="radio"' not in own.text

  revealed = owner.get(panel.path)
  assert "Own reason marker" in revealed.text and "Peer reason marker" in revealed.text
  assert "Reviewer links" not in revealed.text
  assert "Record Debrief" in revealed.text
  colleague = demo.colleague().get(panel.path)
  assert colleague.status_code == 200 and "Revealed" in colleague.text
  assert "Own reason marker" not in colleague.text and "Peer reason marker" not in colleague.text
  assert 'action="' + panel.path + '/debrief"' not in colleague.text


def test_each_guest_route_refuses_the_other_routes_token(demo: Demo, token_keys: TokenKeys) -> None:
  panel = _new_panel(demo.browser("SI_RECRUITER"))
  scorecard_token = panel.links["Risk lead"].rsplit("/", 1)[-1]
  shortlist_token = sign_guest(
    token_keys.guest,
    GuestReviewLinkId("grl_crossover"),
    ShortlistScope(TenantId("ten_silico"), ShortlistId("shl_crossover")),
  )
  guest = demo.browser()

  refused_by_sharing = guest.get(f"/guest/sharing/{scorecard_token}")
  refused_by_scorecards = guest.get(f"/guest/scorecards/{shortlist_token}")
  posted = guest.post(f"/guest/scorecards/{shortlist_token}", data=_rate(5, "Crossover"))

  _assert_guest_page(refused_by_sharing, 404)
  assert "Shortlist unavailable" in refused_by_sharing.text
  for refused in (refused_by_scorecards, posted):
    _assert_guest_page(refused, 404)
    assert "Scorecard unavailable" in refused.text
  assert guest.get(panel.links["Risk lead"]).status_code == 200


def test_an_expired_token_or_grant_is_refused_with_410(
  demo: Demo, postgres: Postgres, token_keys: TokenKeys
) -> None:
  owner = demo.browser("SI_RECRUITER")
  panel = _new_panel(owner)
  link = panel.links["Risk lead"]
  now = datetime.now(UTC)
  expired_token = sign_claims(
    token_keys.guest,
    {
      "iss": ISSUER,
      "aud": GUEST_AUDIENCE,
      "iat": int((now - timedelta(minutes=5)).timestamp()),
      "exp": int((now - timedelta(minutes=2)).timestamp()),
      "jti": "asg_expired",
      "tenant_id": "ten_silico",
      "assignment_id": "asg_expired",
    },
  )
  guest = demo.browser()
  _assert_guest_page(guest.get(f"/guest/scorecards/{expired_token}"), 410)

  # The token is inside its signed lifetime, but the grant expired on the database clock.
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
        UPDATE scorecard_assignments SET expires_at = issued_at + interval '1 millisecond'
        WHERE reviewer_label = 'Risk lead'
      """)
    )
  _assert_guest_page(guest.get(link), 410)
  _assert_guest_page(_submit(guest, link, 3, "Too late"), 410)
  assert set(_links(owner.get(panel.path))) == {"Hiring manager"}
  forged = sign_claims(
    token_keys.guest,
    {
      "iss": ISSUER,
      "aud": GUEST_AUDIENCE,
      "iat": int(now.timestamp()),
      "exp": int((now + timedelta(hours=1)).timestamp()),
      "jti": "asg_unknown",
      "tenant_id": "ten_silico",
      "assignment_id": "asg_unknown",
    },
  )
  _assert_guest_page(guest.get(f"/guest/scorecards/{forged}"), 404)


def test_closing_early_shows_the_rest_that_the_panel_has_closed(demo: Demo) -> None:
  owner = demo.browser("SI_RECRUITER")
  panel = _new_panel(owner)
  risk, hiring = demo.browser(), demo.browser()
  assert _submit(risk, panel.links["Risk lead"], 4, "Before the close").status_code == 303

  close = f"{panel.path}/close"
  assert demo.colleague().post(close, headers=FORM_HEADERS).status_code == 403
  closed = owner.post(close, headers=FORM_HEADERS, follow_redirects=False)
  assert (closed.status_code, closed.headers["location"]) == (303, panel.path)

  page = owner.get(panel.path)
  assert "Did not submit" in page.text and "closed early" in page.text
  assert "Close Panel early" not in page.text
  late = hiring.get(panel.links["Hiring manager"])
  _assert_guest_page(late, 200)
  assert "This Panel has closed" in late.text and "Before the close" not in late.text
  _assert_guest_page(_submit(hiring, panel.links["Hiring manager"], 3, "After the close"), 409)
  assert "Before the close" in risk.get(panel.links["Risk lead"]).text
  assert owner.post(close, headers=FORM_HEADERS, follow_redirects=False).status_code == 303


def test_the_owner_records_a_debrief_and_a_correction_that_keeps_both(demo: Demo) -> None:
  owner = demo.browser("SI_RECRUITER")
  panel = _new_panel(owner)
  assert _debrief(owner, panel, "hire", "Too early").status_code == 409
  assert owner.post(f"{panel.path}/close", headers=FORM_HEADERS).status_code == 200

  assert _debrief(owner, panel, "hire", " ").status_code == 422
  assert _debrief(demo.colleague(), panel, "hire", "Not mine").status_code == 403
  first = _debrief(owner, panel, "hire", "Strong reconciliation case")
  again = _debrief(owner, panel, "hire", "Strong reconciliation case")
  assert (first.status_code, again.status_code) == (303, 303)
  page = owner.get(panel.path)
  current = re.findall(r'name="supersedes" value="(dbf_[0-9a-f]+)"', page.text)
  assert len(current) == 1 and page.text.count("data-debrief=") == 1

  stale = _debrief(owner, panel, "no_hire", "Written on a stale page")
  assert stale.status_code == 409 and "Another Debrief was recorded" in stale.text
  corrected = _debrief(owner, panel, "no_hire", "Notice period too long", current[0])
  assert corrected.status_code == 303
  history = owner.get(panel.path).text
  assert history.count("data-debrief=") == 2
  assert "(current)" in history and "(superseded)" in history
  assert history.index("Notice period too long") < history.index("Strong reconciliation case")
  assert "Written on a stale page" not in history


def test_sending_the_new_panel_form_twice_creates_one_panel(demo: Demo, postgres: Postgres) -> None:
  owner = demo.browser("SI_RECRUITER")
  form = owner.get("/scorecards/new")
  key = OPERATION_KEY.search(form.text)
  assert key is not None
  data = {"operation_key": key[1], "candidate": CANDIDATE, "reviewers": REVIEWERS}

  sent = [
    owner.post("/scorecards/", data=data, headers=FORM_HEADERS, follow_redirects=False)
    for _ in range(2)
  ]

  assert [response.status_code for response in sent] == [303, 303]
  assert sent[0].headers["location"] == sent[1].headers["location"]
  assert owner.get("/scorecards/").text.count("data-panel=") == 1
  with postgres.bypassing_rls() as connection:
    assert connection.execute(text("SELECT count(*) FROM scorecard_panels")).scalar_one() == 1
  assert _create(owner).headers["location"] != sent[0].headers["location"]


def test_a_form_the_recruiter_or_reviewer_must_fix_is_shown_again_with_their_input(
  demo: Demo,
) -> None:
  owner = demo.browser("SI_RECRUITER")
  repeated = _create(owner, reviewers="Risk lead\nRisk lead")
  assert repeated.status_code == 422
  assert "each different" in repeated.text and "Risk lead\nRisk lead" in repeated.text

  panel = _new_panel(owner)
  guest = demo.browser()
  missing = _rate(4, "Kept reason") | {f"reason-{RUBRIC_CRITERIA[0]['key']}": ""}
  shown = guest.post(panel.links["Risk lead"], data=missing, follow_redirects=False)
  _assert_guest_page(shown, 422)
  assert "Kept reason" in shown.text and "checked" in shown.text
  assert 'type="radio"' in guest.get(panel.links["Risk lead"]).text
