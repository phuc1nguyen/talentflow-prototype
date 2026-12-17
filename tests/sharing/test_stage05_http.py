"""Seeded Stage 05 through the HTTP app and a real application-role database."""

import html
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

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import text
from support import CARBON_BANK, Postgres, TokenKeys, app_settings, recruiter_token, sign_in

from talentflow.__main__ import build_app
from talentflow.adapters.http.auth import RECRUITER_COOKIE
from talentflow.adapters.identity.tokens import (
  GUEST_AUDIENCE,
  ISSUER,
  JwtTokenVerifier,
  sign_claims,
  sign_guest,
)
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.sharing import BoundSharingStore
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists
from talentflow.adapters.postgres.shortlists.seed import (
  REFERENCE_SCOPE,
  approve_fixture_replacement,
  seed_stage05,
)
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.config import Settings
from talentflow.core.identity import ShortlistReviewer
from talentflow.core.sharing.events import LinkOutcome, RevokeReason
from talentflow.core.telemetry import Ref, TelemetryEvent, UiTrigger
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
)

ORIGIN = "http://127.0.0.1:8090"
FORM_HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
REFERENCE = "ssl_7f2pk4x8"
OTHER_PUBLICATION = "ssl_6b3zr7j2"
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
INVITATION = re.compile(r'<input\b[^>]*name="invitation"[^>]*>')
INPUT_VALUE = re.compile(r'\bvalue="([^"]+)"')
COUNTS = text("""
  SELECT (SELECT count(*) FROM sharing_publications), (SELECT count(*) FROM sharing_grants)
""")


@dataclass
class Demo:
  settings: Settings
  keys: TokenKeys
  stack: ExitStack

  def app(self, events: MemorySink | None = None) -> FastAPI:
    return build_app(self.settings, events or MemorySink())

  def browser(
    self, app: FastAPI, *, alias: str | None = None, stack: ExitStack | None = None
  ) -> TestClient:
    browser = (stack or self.stack).enter_context(TestClient(app, base_url=ORIGIN))
    if alias is not None:
      sign_in(browser, recruiter_token(self.keys, alias))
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
  with ExitStack() as stack:
    yield Demo(app_settings(postgres, token_keys, tmp_path), token_keys, stack)


def _form(*, source: str = REFERENCE, revision: int = 1) -> dict[str, str]:
  return {"source": source, "revision": str(revision)}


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


def _reviewer(invitation: str, keys: TokenKeys) -> ShortlistReviewer:
  verifier = JwtTokenVerifier(
    recruiter_keys=keys.recruiter.key_set(), guest_keys=keys.guest.key_set()
  )
  result = verifier.reviewer(invitation.rsplit("/", 1)[-1])
  if not isinstance(result, ShortlistReviewer):
    pytest.fail("Published invitation could not be verified")
  return result


def _guest_path(token: str) -> str:
  return f"/guest/sharing/{token}"


def _assert_absent(*, contents: str, forbidden: tuple[str, ...]) -> None:
  # Assert without introspection so a failing test cannot print a URL or cookie.
  if any(value in contents for value in forbidden):
    pytest.fail("Private material appeared at the sharing boundary")


def _assert_guest_headers(response: Response) -> None:
  assert response.headers.get("Cache-Control") == "no-store"
  assert response.headers.get("Referrer-Policy") == "no-referrer"


def _assert_refused(response: Response, status: int, *forbidden: str) -> None:
  assert response.status_code == status
  _assert_guest_headers(response)
  _assert_absent(contents=response.text, forbidden=("Candidate A", SAFE_LINE, *forbidden))


def test_a_valid_link_shows_the_guest_redacted_pages_after_restart(
  demo: Demo,
  database: Database,
  postgres: Postgres,
  caplog: pytest.LogCaptureFixture,
) -> None:
  caplog.set_level(logging.INFO, logger="talentflow")
  with ExitStack() as before_restart:
    recruiter = demo.browser(demo.app(), alias="SI_RECRUITER", stack=before_restart)
    picker = recruiter.get("/sharing/")
    assert picker.status_code == 200
    assert SAFE_LINE in picker.text
    assert 'data-source-shortlist="ssl_7f2pk4x8"' in picker.text

    published = _mutate(recruiter, "publish", _rendered_form(picker, "publish", REFERENCE))
    assert '<button type="button" class="secondary" data-copy="invitation">Copy</button>' in (
      published.text
    )
    assert recruiter.get("/static/copy.js").status_code == 200
    invitation = _invitation(published)
    recruiter_session = recruiter.cookies[RECRUITER_COOKIE]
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
    assert row.expires_at - row.issued_at == timedelta(hours=72)

  restarted = demo.app()
  recruiter = demo.browser(restarted)
  recruiter.cookies.set(RECRUITER_COOKIE, recruiter_session)
  saved = recruiter.get("/sharing/")
  assert saved.status_code == 200
  _assert_absent(contents=saved.text, forbidden=(token, 'name="invitation"', *RAW_ONLY))
  assert "Saved publications" in saved.text
  assert "Link ready" in saved.text

  for guest in (demo.browser(restarted), demo.browser(restarted), demo.browser(demo.app())):
    shared = guest.get(invitation)
    assert shared.status_code == 200
    _assert_guest_headers(shared)
    assert "Candidate A" in shared.text
    assert SAFE_LINE in shared.text
    assert '<meta name="robots" content="noindex">' in shared.text
    assert "rail-nav" not in shared.text
    assert not guest.cookies
    _assert_absent(
      contents=shared.text, forbidden=(token, "Approved Shortlists", "Sign in", *RAW_ONLY)
    )

  app_logs = "\n".join(
    record.getMessage() for record in caplog.records if record.name.startswith("talentflow")
  )
  with postgres.bypassing_rls() as connection:
    records = (
      connection.execute(
        text("""
        SELECT to_jsonb(p)::text FROM sharing_publications p
        UNION ALL SELECT to_jsonb(g)::text FROM sharing_grants g
      """)
      )
      .scalars()
      .all()
    )
  _assert_absent(
    contents="\n".join([app_logs, *cast(list[str], records)]),
    forbidden=(token, recruiter_session, *RAW_ONLY),
  )


def test_a_revoked_grant_is_refused_on_the_very_next_request(
  demo: Demo, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form()))
  token = invitation.rsplit("/", 1)[-1]
  guest = demo.browser(app)
  assert guest.get(invitation).status_code == 200

  revocation = _rendered_form(recruiter.get("/sharing/"), "revoke", REFERENCE)
  assert revocation["prior_publication"] == _reviewer(invitation, token_keys).scope.shortlist.value
  revoked = _mutate(recruiter, "revoke", revocation)
  assert revoked.status_code == 200
  assert "Guest Review Link revoked." in revoked.text
  _assert_absent(contents=revoked.text, forbidden=('name="invitation"',))

  _assert_refused(guest.get(invitation), 404, token)
  _assert_refused(demo.browser(demo.app()).get(invitation), 404, token)
  assert _mutate(recruiter, "revoke", revocation).status_code == 200
  saved = recruiter.get("/sharing/")
  assert "Link revoked" in saved.text
  assert 'action="/sharing/revoke"' not in saved.text


def test_an_expired_token_or_grant_is_refused(
  demo: Demo, database: Database, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  target = _reviewer(_invitation(_mutate(recruiter, "publish", _form())), token_keys)
  now = datetime.now(UTC)
  expired_token = sign_claims(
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
  _assert_refused(demo.browser(app).get(_guest_path(expired_token)), 410, expired_token)

  # A token inside its signed lifetime is refused once its grant expired on the database clock.
  scope = ShortlistScope(REFERENCE_SCOPE.tenant, ShortlistId("shl_grant_clock"))
  grant = GuestReviewLinkId("grl_grant_clock")
  with database.transaction(REFERENCE_SCOPE) as connection:
    clock = cast(datetime, connection.execute(text("SELECT CURRENT_TIMESTAMP")).scalar_one())
    approved = BoundApprovedShortlists(connection).get_for_release(
      SourceShortlistId(OTHER_PUBLICATION), 1
    )
    assert approved is not None
    store = BoundSharingStore(connection)
    issued = clock - timedelta(minutes=5)
    store.add_publication(
      approved, scope.shortlist, actor=ActorId("act_2c7hn5q8"), published_at=issued
    )
    store.add_grant(
      scope.tenant,
      scope.shortlist,
      grant,
      issued_at=issued,
      expires_at=clock - timedelta(minutes=1),
    )
  valid_signature = _guest_path(sign_guest(token_keys.guest, grant, scope))
  _assert_refused(demo.browser(app).get(valid_signature), 410)


def test_only_the_exact_grant_opens_its_own_shortlist(demo: Demo, token_keys: TokenKeys) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form()))
  other = _reviewer(
    _invitation(_mutate(recruiter, "publish", _form(source=OTHER_PUBLICATION))), token_keys
  )
  target = _reviewer(invitation, token_keys)
  guest = demo.browser(app)
  refusals: list[str] = []
  for forged in (
    "not-an-invitation",
    sign_guest(token_keys.guest, target.link, other.scope),
    sign_guest(token_keys.guest, other.link, target.scope),
    sign_guest(token_keys.guest, target.link, ShortlistScope(CARBON_BANK, target.scope.shortlist)),
    sign_guest(token_keys.guest, GuestReviewLinkId("grl_unknown"), target.scope),
  ):
    refused = guest.get(_guest_path(forged))
    _assert_refused(refused, 404, forged)
    refusals.append(refused.text)
  assert len(set(refusals)) == 1
  assert guest.get(invitation).status_code == 200


def test_withdrawal_revokes_the_link_and_stops_future_release(
  demo: Demo, postgres: Postgres, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form(source=WITHDRAWAL)))
  publication = _reviewer(invitation, token_keys).scope.shortlist.value
  guest = demo.browser(app)
  assert guest.get(invitation).status_code == 200

  form = _form(source=WITHDRAWAL) | {"prior_publication": publication}
  assert _mutate(recruiter, "withdraw", form).status_code == 200
  _assert_refused(guest.get(invitation), 404)
  assert _mutate(recruiter, "withdraw", form).status_code == 200
  assert 'data-source-shortlist="ssl_9q4pn2s5"' not in recruiter.get("/sharing/").text
  assert _mutate(recruiter, "publish", _form(source=WITHDRAWAL)).status_code == 404
  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1)
    assert (
      connection.execute(text("SELECT revoked_at IS NOT NULL FROM sharing_grants")).scalar_one()
      is True
    )


def test_replacement_on_a_new_approved_revision_revokes_the_old_link(
  demo: Demo, database: Database, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  first = _invitation(_mutate(recruiter, "publish", _form()))
  published = _reviewer(first, token_keys).scope.shortlist.value
  guest = demo.browser(app)
  assert guest.get(first).status_code == 200

  replacement_form = _form(revision=2) | {"prior_publication": published}
  assert _mutate(recruiter, "replace", replacement_form).status_code == 404
  assert (
    _mutate(recruiter, "replace", _form() | {"prior_publication": published}).status_code == 404
  )
  assert guest.get(first).status_code == 200

  approve_fixture_replacement(database)
  replacement = _invitation(_mutate(recruiter, "replace", replacement_form))
  second = _reviewer(replacement, token_keys)
  assert second.scope.shortlist.value != published
  _assert_refused(guest.get(first), 404)
  shared = guest.get(replacement)
  assert shared.status_code == 200
  assert "Revision two rehearsal" in shared.text
  assert _mutate(recruiter, "replace", replacement_form).status_code == 404

  with database.transaction(REFERENCE_SCOPE) as connection:
    histories = connection.execute(
      text("""
        SELECT p.revision, p.replaced_at IS NOT NULL, g.revoked_at IS NOT NULL
        FROM sharing_publications p JOIN sharing_grants g
          ON (p.tenant_id, p.id) = (g.tenant_id, g.publication_id)
        ORDER BY p.revision
      """)
    ).all()
    assert [tuple(row) for row in histories] == [(1, True, True), (2, False, False)]


def test_higher_approval_can_replace_a_withdrawn_publication(
  demo: Demo, database: Database, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  initial = _invitation(_mutate(recruiter, "publish", _form()))
  original_publication = _reviewer(initial, token_keys).scope.shortlist.value
  withdrawal = _form() | {"prior_publication": original_publication}
  assert _mutate(recruiter, "withdraw", withdrawal).status_code == 200

  approve_fixture_replacement(database)
  picker = recruiter.get("/sharing/")
  replacement = _rendered_form(picker, "replace", REFERENCE, revision=2)
  assert replacement["prior_publication"] == original_publication
  invitation = _invitation(_mutate(recruiter, "replace", replacement))
  assert _reviewer(invitation, token_keys).scope.shortlist.value != original_publication
  shared = demo.browser(app).get(invitation)
  assert shared.status_code == 200
  assert "Revision two rehearsal" in shared.text


def test_publish_requires_verified_role_pod_and_current_approval(
  demo: Demo, postgres: Postgres
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  form = _form()
  credentialless = demo.browser(app)
  assert _mutate(credentialless, "publish", form).status_code == 401

  other_pod = demo.browser(app, alias="SI_RECRUITER_OTHER_POD")
  for browser in (
    other_pod,
    demo.browser(app, alias="SI_NO_POD"),
    demo.browser(app, alias="CB_T2"),
  ):
    assert _mutate(browser, "publish", form).status_code == 404

  for unavailable in ("ssl_8q2vt7m4", "ssl_2t7jc4h9", OTHER_POD, CARBON):
    assert _mutate(recruiter, "publish", form | {"source": unavailable}).status_code == 404
  assert _mutate(recruiter, "publish", form | {"revision": "2"}).status_code == 404
  assert _mutate(recruiter, "publish", form, headers={}).status_code == 403
  assert (
    _mutate(recruiter, "publish", form, headers={"Origin": "http://elsewhere.invalid"}).status_code
    == 403
  )
  assert _mutate(recruiter, "reissue", form).status_code == 404
  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (0, 0)

  _invitation(_mutate(recruiter, "publish", form))
  assert _mutate(recruiter, "publish", form).status_code == 409
  other_invitation = _invitation(_mutate(other_pod, "publish", _form(source=OTHER_POD)))
  assert demo.browser(app).get(other_invitation).status_code == 200


def test_concurrent_publishes_of_one_revision_create_one_link(
  demo: Demo, postgres: Postgres, database: Database
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  second_request = demo.browser(app)
  second_request.cookies.set(RECRUITER_COOKIE, recruiter.cookies[RECRUITER_COOKIE])
  with ThreadPoolExecutor(max_workers=2) as pool:
    submissions = (
      pool.submit(_mutate, recruiter, "publish", _form()),
      pool.submit(_mutate, second_request, "publish", _form()),
    )
    responses = [submission.result() for submission in submissions]
  assert sorted(response.status_code for response in responses) == [200, 409]
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1)
  with postgres.app_without_scope() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (0, 0)


@pytest.mark.parametrize("alias", ["CB_T2", "SI_RECRUITER_OTHER_POD"])
def test_publication_management_rejects_foreign_scope_without_changes(
  demo: Demo, database: Database, postgres: Postgres, token_keys: TokenKeys, alias: str
) -> None:
  app = demo.app()
  authorized = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(authorized, "publish", _form()))
  published = _reviewer(invitation, token_keys)
  approve_fixture_replacement(database)

  other = demo.browser(app, alias=alias)
  for action in ("replace", "revoke", "withdraw"):
    form = _form(revision=2 if action == "replace" else 1) | {
      "prior_publication": published.scope.shortlist.value
    }
    response = _mutate(other, action, form)
    assert response.status_code == 404, action
    _assert_absent(contents=response.text, forbidden=(SAFE_LINE, 'name="invitation"'))

  with postgres.bypassing_rls() as connection:
    assert tuple(connection.execute(COUNTS).one()) == (1, 1)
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
  assert demo.browser(app).get(invitation).status_code == 200


def test_carbon_stage05_only_control_can_open_its_own_publication(
  demo: Demo, token_keys: TokenKeys
) -> None:
  app = demo.app()
  recruiter = demo.browser(app, alias="CB_T2")
  invitation = _invitation(_mutate(recruiter, "publish", _form(source=CARBON)))
  claim = _reviewer(invitation, token_keys)
  assert claim.scope.tenant.value == "ten_carbon_bank"
  guest = demo.browser(app)
  shared = guest.get(invitation)
  assert shared.status_code == 200
  assert "Carbon panel access control" in shared.text
  _assert_absent(
    contents=shared.text,
    forbidden=("cand_6j8pz5m4", "req_7w3vk2r9", "Approved Shortlists", *RAW_ONLY),
  )
  assert _mutate(guest, "publish", _form(source=CARBON)).status_code == 401


def _named(events: MemorySink, name: str) -> list[TelemetryEvent]:
  return [event for event in events.events if event.event_name == name]


def test_publish_open_and_revoke_each_emit_once_with_the_link_outcome(
  demo: Demo, token_keys: TokenKeys, postgres: Postgres
) -> None:
  events = MemorySink()
  app = demo.app(events)
  recruiter = demo.browser(app, alias="SI_RECRUITER")
  invitation = _invitation(_mutate(recruiter, "publish", _form()))
  reviewer = _reviewer(invitation, token_keys)
  guest = demo.browser(app)
  guest.get(invitation)
  revoke = _form() | {"prior_publication": reviewer.scope.shortlist.value}
  _mutate(recruiter, "revoke", revoke)
  _mutate(recruiter, "revoke", revoke)
  guest.get(invitation)
  with postgres.bypassing_rls() as connection:
    connection.execute(text("UPDATE sharing_grants SET revoked_at = NULL"))
    connection.execute(text("UPDATE sharing_grants SET expires_at = CURRENT_TIMESTAMP"))
  guest.get(invitation)

  link = reviewer.link.ref
  [published] = _named(events, "sharing.shortlist_published")
  assert published.ui_trigger == UiTrigger("publish_shortlist")
  assert published.tenant_context.tenant == Ref("ten_silico")
  assert published.properties["shortlist"] == reviewer.scope.shortlist.ref
  assert published.properties["guest_review_link"] == link
  assert published.properties["candidate_count"] == 1
  tier = published.properties["confidentiality_tier"]
  assert isinstance(tier, int)
  [revoked] = _named(events, "sharing.guest_link_revoked")
  assert revoked.properties["guest_review_link"] == link
  assert revoked.properties["reason"] is RevokeReason.revoked
  assert revoked.ui_trigger == UiTrigger("revoke_link")
  opened = _named(events, "sharing.guest_link_opened")
  assert [event.properties["outcome"] for event in opened] == [
    LinkOutcome.shown,
    LinkOutcome.revoked,
    LinkOutcome.expired,
  ]
  assert {event.properties["guest_review_link"] for event in opened} == {link}
  assert all(event.tenant_context == published.tenant_context for event in [*opened, revoked])
  assert all(e.properties["confidentiality_tier"] == tier for e in [*opened, revoked])


def test_withdrawal_and_replacement_name_why_the_link_was_revoked(
  demo: Demo, database: Database, token_keys: TokenKeys
) -> None:
  events = MemorySink()
  recruiter = demo.browser(demo.app(events), alias="SI_RECRUITER")
  first = _reviewer(_invitation(_mutate(recruiter, "publish", _form())), token_keys)
  approve_fixture_replacement(database)
  replace = _form(revision=2) | {"prior_publication": first.scope.shortlist.value}
  _invitation(_mutate(recruiter, "replace", replace))
  withdrawn = _reviewer(
    _invitation(_mutate(recruiter, "publish", _form(source=WITHDRAWAL))), token_keys
  )
  withdraw = _form(source=WITHDRAWAL) | {"prior_publication": withdrawn.scope.shortlist.value}
  _mutate(recruiter, "withdraw", withdraw)

  revoked = _named(events, "sharing.guest_link_revoked")
  assert [(e.properties["guest_review_link"], e.properties["reason"]) for e in revoked] == [
    (first.link.ref, RevokeReason.replaced),
    (withdrawn.link.ref, RevokeReason.withdrawn),
  ]
  triggers = [e.ui_trigger for e in _named(events, "sharing.shortlist_published")]
  assert triggers == [
    UiTrigger("publish_shortlist"),
    UiTrigger("replace_shortlist"),
    UiTrigger("publish_shortlist"),
  ]
