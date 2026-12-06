"""Publication storage uses the same non-owner login as the demo."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from support import Postgres

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.sharing import BoundSharingStore, SharingStore
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists
from talentflow.adapters.postgres.shortlists.seed import CARBON_SCOPE, seed_carbon_control
from talentflow.core.tenancy import (
  ActorId,
  ConfidentialityTier,
  GuestReviewLinkId,
  ReviewerActorScope,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
  TenantId,
)

PUBLICATION = ShortlistId("shl_carbon_control")
SOURCE = SourceShortlistId("ssl_5d8mr3h7")
GRANT = GuestReviewLinkId("grl_carbon_control")
ACTOR = ActorId("act_5y4js6t8")
GUEST = ShortlistScope(CARBON_SCOPE.tenant, PUBLICATION)


@pytest.fixture
def published(database: Database) -> datetime:
  seed_carbon_control(database)
  issued = datetime.now(UTC) - timedelta(seconds=1)
  with database.transaction(CARBON_SCOPE) as connection:
    approved = BoundApprovedShortlists(connection).get_for_release(SOURCE, 1)
    assert approved is not None
    store = BoundSharingStore(connection)
    store.add_publication(approved, PUBLICATION, actor=ACTOR, published_at=issued)
    store.add_grant(
      CARBON_SCOPE.tenant,
      PUBLICATION,
      GRANT,
      issued_at=issued,
      expires_at=issued + timedelta(days=1),
    )
  return issued


def test_a_fresh_store_reads_only_the_saved_redacted_packet(
  published: datetime, postgres: Postgres
) -> None:
  reopened = Database(postgres.app_url)
  try:
    store = SharingStore(reopened)
    packet = store.read_packet(GUEST)
    assert packet is not None
    [candidate] = packet
    assert candidate.label == "Candidate A"
    assert candidate.pages[-1].text.endswith("Carbon panel access control")
    assert "cand_6j8pz5m4" not in repr(packet)
    assert "cv-marker@bp02.invalid" not in repr(packet)
    assert store.read_packet(replace(GUEST, shortlist=ShortlistId("shl_other"))) is None
    assert store.read_packet(replace(GUEST, tenant=TenantId("ten_silico"))) is None
    with reopened.transaction(GUEST) as connection:
      grant = BoundSharingStore(connection).get_grant(GUEST.tenant, PUBLICATION, GRANT)
      assert grant is not None
      assert grant.issued_at == published
      assert grant.redeemed_at is None and grant.revoked_at is None
      count_projections = text("SELECT count(*) FROM approved_shortlist_revisions")
      assert connection.execute(count_projections).scalar_one() == 0
  finally:
    reopened.dispose()


def test_unscoped_reviewer_and_lower_clearance_transactions_see_no_publication_rows(
  published: datetime, database: Database, postgres: Postgres
) -> None:
  counts = text("""
    SELECT (SELECT count(*) FROM sharing_publications), (SELECT count(*) FROM sharing_grants)
  """)
  with postgres.app_without_scope() as connection:
    assert tuple(connection.execute(counts).one()) == (0, 0)
  with database.transaction(ReviewerActorScope(GUEST.tenant, ACTOR)) as connection:
    assert tuple(connection.execute(counts).one()) == (0, 0)
  lower_clearance = replace(CARBON_SCOPE, clearance=ConfidentialityTier.standard)
  with database.transaction(lower_clearance) as connection:
    assert tuple(connection.execute(counts).one()) == (0, 0)
  with database.transaction(CARBON_SCOPE) as connection:
    assert tuple(connection.execute(counts).one()) == (1, 1)


def test_only_exact_guest_scope_can_make_the_redemption_update(
  published: datetime, database: Database
) -> None:
  redeem = text("UPDATE sharing_grants SET redeemed_at = CURRENT_TIMESTAMP RETURNING id")
  with database.transaction(GUEST) as connection:
    assert connection.execute(redeem).scalar_one_or_none() is None
  other_grant = replace(GUEST, redeeming_grant=GuestReviewLinkId("grl_other"))
  with database.transaction(other_grant) as connection:
    assert connection.execute(redeem).scalar_one_or_none() is None
  with (
    pytest.raises(ProgrammingError, match="only the scoped guest can redeem"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    connection.execute(redeem)

  exact_grant = replace(GUEST, redeeming_grant=GRANT)
  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(exact_grant) as connection,
  ):
    connection.execute(text("UPDATE sharing_grants SET revoked_at = CURRENT_TIMESTAMP"))
  with database.transaction(exact_grant) as connection:
    assert connection.execute(redeem).scalar_one() == GRANT.value
  with database.transaction(exact_grant) as connection:
    assert connection.execute(redeem).scalar_one_or_none() is None


def test_app_cannot_edit_or_replace_a_publication_snapshot(
  published: datetime, database: Database
) -> None:
  with (
    pytest.raises(ProgrammingError, match="permission denied"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    connection.execute(text("UPDATE sharing_publications SET packet = '[]'::jsonb"))
  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    approved = BoundApprovedShortlists(connection).get_for_release(SOURCE, 1)
    assert approved is not None
    store = BoundSharingStore(connection)
    store.add_publication(
      replace(approved, candidates=()),
      ShortlistId("shl_changed"),
      actor=ACTOR,
      published_at=published,
    )


def test_only_exact_redeemed_grant_can_create_a_short_session(
  published: datetime, database: Database
) -> None:
  counts = text("SELECT count(*) FROM sharing_read_sessions")
  add_session = text("""
    INSERT INTO sharing_read_sessions
      (tenant_id, publication_id, grant_id, handle_hash, expires_at)
    VALUES (:tenant, :publication, :grant, repeat('a', 64),
      CURRENT_TIMESTAMP + (interval '1 minute' * :minutes))
  """)
  values = {"tenant": GUEST.tenant.value, "publication": PUBLICATION.value, "grant": GRANT.value}
  exact = replace(GUEST, redeeming_grant=GRANT)
  wrong = replace(GUEST, redeeming_grant=GuestReviewLinkId("grl_other"))
  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(exact) as connection,
  ):
    connection.execute(add_session, {**values, "minutes": 15})
  with database.transaction(exact) as connection:
    connection.execute(text("UPDATE sharing_grants SET redeemed_at = CURRENT_TIMESTAMP"))
    connection.execute(add_session, {**values, "minutes": 15})
  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(wrong) as connection,
  ):
    connection.execute(add_session, {**values, "minutes": 15})
  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(exact) as connection,
  ):
    connection.execute(add_session, {**values, "minutes": 16})
  with (
    pytest.raises(IntegrityError, match="unique constraint"),
    database.transaction(exact) as connection,
  ):
    connection.execute(add_session, {**values, "minutes": 15})
  with database.transaction(GUEST) as connection:
    assert connection.execute(counts).scalar_one() == 1
  with database.transaction(CARBON_SCOPE) as connection:
    connection.execute(text("UPDATE sharing_grants SET revoked_at = CURRENT_TIMESTAMP"))
  with database.transaction(GUEST) as connection:
    assert connection.execute(counts).scalar_one() == 0
