"""Publication storage uses the same non-owner login as the demo."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from support import Postgres

from talentflow.adapters.identity.course import DEMO_ACTORS, OTHER_POD
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.sharing import BoundSharingStore, SharingStore
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists, ProjectionWriter
from talentflow.adapters.postgres.shortlists.seed import (
  CARBON_SCOPE,
  REFERENCE_SCOPE,
  prep_fixture,
  seed_carbon_control,
  seed_stage05,
)
from talentflow.core.identity import Reviewer
from talentflow.core.sharing.projection import ApprovedShortlist
from talentflow.core.sharing.workflow import RedeemFailure
from talentflow.core.tenancy import (
  ActorId,
  ConfidentialityTier,
  GuestReviewLinkId,
  RecruiterScope,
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
SILICO_PUBLICATION = ShortlistId("shl_silico_reference")
SILICO_OTHER_PACKET = ShortlistId("shl_silico_other_packet")
SILICO_GRANT = GuestReviewLinkId("grl_silico_reference")
SILICO_ACTOR = DEMO_ACTORS["SI_RECRUITER"].actor_id
SILICO_SOURCE = SourceShortlistId("ssl_7f2pk4x8")
SILICO_OTHER_SOURCE = SourceShortlistId("ssl_6b3zr7j2")

REDEEM = text("UPDATE sharing_grants SET redeemed_at = CURRENT_TIMESTAMP RETURNING id")
REVOKE = text("UPDATE sharing_grants SET revoked_at = CURRENT_TIMESTAMP RETURNING id")
OPERATIONS = text(
  "SELECT operation_key_hash, fingerprint, publication_id, grant_id FROM sharing_operations"
)
SHARING_COUNTS = text("""
  SELECT (SELECT count(*) FROM sharing_publications),
    (SELECT count(*) FROM sharing_grants), (SELECT count(*) FROM sharing_operations)
""")
MARK_REPLACED = text("""
  UPDATE sharing_publications SET replaced_at = :replaced_at
  WHERE tenant_id = :tenant AND id = :publication
  RETURNING replaced_at
""")
REPLACEMENT_MARKER = text("""
  SELECT replaced_at FROM sharing_publications
  WHERE tenant_id = :tenant AND id = :publication
""")


def transaction_time(connection: Connection) -> datetime:
  return cast(datetime, connection.execute(text("SELECT CURRENT_TIMESTAMP")).scalar_one())


def add_operation(
  connection: Connection,
  tenant: TenantId,
  publication: ShortlistId,
  grant: GuestReviewLinkId,
  actor: ActorId,
  *,
  key: str,
) -> None:
  connection.execute(
    text("""
      INSERT INTO sharing_operations
        (tenant_id, publication_id, actor_id, operation_key_hash, fingerprint, grant_id)
      VALUES (:tenant, :publication, :actor, :key, :fingerprint, :grant)
    """),
    {
      "tenant": tenant.value,
      "publication": publication.value,
      "grant": grant.value,
      "actor": actor.value,
      "key": key * 64,
      "fingerprint": "f" * 64,
    },
  )


@pytest.fixture
def carbon_publication(database: Database) -> None:
  seed_carbon_control(database)
  with database.transaction(CARBON_SCOPE) as connection:
    approved = BoundApprovedShortlists(connection).get_for_release(SOURCE, 1)
    assert approved is not None
    BoundSharingStore(connection).add_publication(
      approved, PUBLICATION, actor=ACTOR, published_at=transaction_time(connection)
    )


@pytest.fixture
def published(database: Database, carbon_publication: None) -> datetime:
  with database.transaction(CARBON_SCOPE) as connection:
    issued = transaction_time(connection)
    store = BoundSharingStore(connection)
    store.add_grant(
      CARBON_SCOPE.tenant,
      PUBLICATION,
      GRANT,
      issued_at=issued,
      expires_at=issued + timedelta(days=1),
    )
  return issued


@pytest.fixture
def silico_seeded(database: Database, postgres: Postgres) -> None:
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
      INSERT INTO client_pods (id, tenant_id, name)
      VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod'),
             ('pod_8v6n', 'ten_silico', 'Comparison Pod')
    """)
    )
  seed_stage05(database)


@pytest.fixture
def silico_published(database: Database, silico_seeded: None) -> None:
  with database.transaction(REFERENCE_SCOPE) as connection:
    issued = transaction_time(connection)
    reader = BoundApprovedShortlists(connection)
    store = BoundSharingStore(connection)
    approved = reader.get_for_release(SILICO_SOURCE, 1)
    other = reader.get_for_release(SILICO_OTHER_SOURCE, 1)
    assert approved is not None and other is not None
    store.add_publication(approved, SILICO_PUBLICATION, actor=SILICO_ACTOR, published_at=issued)
    store.add_publication(other, SILICO_OTHER_PACKET, actor=SILICO_ACTOR, published_at=issued)
    store.add_grant(
      REFERENCE_SCOPE.tenant,
      SILICO_PUBLICATION,
      SILICO_GRANT,
      issued_at=issued,
      expires_at=issued + timedelta(days=1),
    )
    add_operation(
      connection, REFERENCE_SCOPE.tenant, SILICO_PUBLICATION, SILICO_GRANT, SILICO_ACTOR, key="a"
    )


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
  with database.transaction(GUEST) as connection:
    assert connection.execute(REDEEM).scalar_one_or_none() is None
  other_grant = replace(GUEST, redeeming_grant=GuestReviewLinkId("grl_other"))
  with database.transaction(other_grant) as connection:
    assert connection.execute(REDEEM).scalar_one_or_none() is None
  with (
    pytest.raises(ProgrammingError, match="only the scoped guest can redeem"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    connection.execute(REDEEM)

  exact_grant = replace(GUEST, redeeming_grant=GRANT)
  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(exact_grant) as connection,
  ):
    connection.execute(text("UPDATE sharing_grants SET revoked_at = CURRENT_TIMESTAMP"))
  with database.transaction(exact_grant) as connection:
    assert connection.execute(REDEEM).scalar_one() == GRANT.value
  with database.transaction(exact_grant) as connection:
    assert connection.execute(REDEEM).scalar_one_or_none() is None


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


def test_silico_recruiter_can_load_the_published_revision_grant_and_operation(
  silico_published: None, database: Database
) -> None:
  with database.transaction(REFERENCE_SCOPE) as connection:
    publication = connection.execute(
      text("""
        SELECT source_shortlist_id, revision, client_pod_id FROM sharing_publications WHERE id = :id
      """),
      {"id": SILICO_PUBLICATION.value},
    ).one()
    assert tuple(publication) == ("ssl_7f2pk4x8", 1, "pod_7p2m")
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (2, 1, 1)
    assert tuple(connection.execute(OPERATIONS).one()) == (
      "a" * 64,
      "f" * 64,
      SILICO_PUBLICATION.value,
      SILICO_GRANT.value,
    )


@pytest.mark.parametrize("alias", ["SI_RECRUITER_OTHER_POD", "SI_NO_POD"])
def test_other_silico_scopes_cannot_read_or_change_reference_sharing_state(
  alias: str, silico_published: None, database: Database
) -> None:
  actor = DEMO_ACTORS[alias]
  scope = actor.scope
  assert isinstance(scope, RecruiterScope)
  with database.transaction(scope) as connection:
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (0, 0, 0)
    assert connection.execute(REVOKE).scalar_one_or_none() is None

  # The withdrawal-trial projection is approved at seed and has no publication.
  approved = prep_fixture("SI_WITHDRAWN")
  assert isinstance(approved, ApprovedShortlist)
  with (
    pytest.raises(ProgrammingError, match=r"row-level security.*sharing_publications"),
    database.transaction(scope) as connection,
  ):
    BoundSharingStore(connection).add_publication(
      approved,
      ShortlistId("shl_trial"),
      actor=actor.actor_id,
      published_at=transaction_time(connection),
    )
  with (
    pytest.raises(ProgrammingError, match=r"row-level security.*sharing_grants"),
    database.transaction(scope) as connection,
  ):
    issued = transaction_time(connection)
    BoundSharingStore(connection).add_grant(
      scope.tenant,
      SILICO_OTHER_PACKET,
      GuestReviewLinkId("grl_trial"),
      issued_at=issued,
      expires_at=issued + timedelta(days=1),
    )
  with (
    pytest.raises(ProgrammingError, match=r"row-level security.*sharing_operations"),
    database.transaction(scope) as connection,
  ):
    add_operation(
      connection, scope.tenant, SILICO_PUBLICATION, SILICO_GRANT, actor.actor_id, key="b"
    )

  with database.transaction(REFERENCE_SCOPE) as connection:
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (2, 1, 1)
    assert connection.execute(REVOKE).scalar_one() == SILICO_GRANT.value


@pytest.mark.parametrize(
  "scope",
  [
    GUEST,
    ReviewerActorScope(CARBON_SCOPE.tenant, ActorId("act_3r8xn2q6")),
    replace(CARBON_SCOPE, clearance=ConfidentialityTier.standard),
  ],
  ids=["publication_guest", "reviewer_actor", "lower_clearance"],
)
def test_operation_state_requires_publishers_recruiter_scope(
  scope: RecruiterScope | ReviewerActorScope | ShortlistScope,
  published: datetime,
  database: Database,
) -> None:
  with database.transaction(CARBON_SCOPE) as connection:
    add_operation(connection, GUEST.tenant, PUBLICATION, GRANT, ACTOR, key="a")
  with database.transaction(scope) as connection:
    assert connection.execute(OPERATIONS).all() == []
  with (
    pytest.raises(ProgrammingError, match=r"row-level security.*sharing_operations"),
    database.transaction(scope) as connection,
  ):
    add_operation(connection, GUEST.tenant, PUBLICATION, GRANT, ACTOR, key="b")
  with database.transaction(CARBON_SCOPE) as connection:
    assert tuple(connection.execute(OPERATIONS).one()) == (
      "a" * 64,
      "f" * 64,
      PUBLICATION.value,
      GRANT.value,
    )


def test_storage_rejects_publication_from_a_withdrawn_revision(
  silico_seeded: None, database: Database
) -> None:
  withdrawn = prep_fixture("SI_SEEDED_WITHDRAWN")
  assert isinstance(withdrawn, ApprovedShortlist)
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert (
      connection.execute(
        text("""
        SELECT withdrawn_at IS NOT NULL FROM approved_shortlist_revisions
        WHERE source_shortlist_id = :source AND revision = :revision
      """),
        {"source": withdrawn.source_shortlist_id.value, "revision": withdrawn.revision},
      ).scalar_one()
      is True
    )
  with (
    pytest.raises(ProgrammingError, match=r"row-level security.*sharing_publications"),
    database.transaction(REFERENCE_SCOPE) as connection,
  ):
    BoundSharingStore(connection).add_publication(
      withdrawn,
      ShortlistId("shl_withdrawn"),
      actor=SILICO_ACTOR,
      published_at=transaction_time(connection),
    )
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (0, 0, 0)


@pytest.mark.parametrize(
  "scope",
  [
    replace(REFERENCE_SCOPE, pods=frozenset({OTHER_POD})),
    replace(REFERENCE_SCOPE, pods=frozenset()),
  ],
  ids=["wrong_pod", "no_pod"],
)
def test_replacement_marker_requires_the_publications_pod(
  scope: RecruiterScope, silico_published: None, database: Database
) -> None:
  target = {"tenant": REFERENCE_SCOPE.tenant.value, "publication": SILICO_PUBLICATION.value}
  with database.transaction(scope) as connection:
    assert (
      connection.execute(
        MARK_REPLACED, {**target, "replaced_at": transaction_time(connection)}
      ).all()
      == []
    )
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert connection.execute(REPLACEMENT_MARKER, target).scalar_one() is None


@pytest.mark.parametrize(
  "scope",
  [replace(CARBON_SCOPE, clearance=ConfidentialityTier.standard), GUEST],
  ids=["lower_clearance", "publication_guest"],
)
def test_replacement_marker_requires_recruiter_clearance(
  scope: RecruiterScope | ShortlistScope, published: datetime, database: Database
) -> None:
  target = {"tenant": CARBON_SCOPE.tenant.value, "publication": PUBLICATION.value}
  with database.transaction(scope) as connection:
    visible = connection.execute(REPLACEMENT_MARKER, target).all()
    assert visible == ([(None,)] if isinstance(scope, ShortlistScope) else [])
    assert (
      connection.execute(
        MARK_REPLACED, {**target, "replaced_at": transaction_time(connection)}
      ).all()
      == []
    )
  with database.transaction(CARBON_SCOPE) as connection:
    assert connection.execute(REPLACEMENT_MARKER, target).scalar_one() is None


def test_scoped_recruiter_can_mark_a_publication_replaced_once(
  published: datetime, database: Database
) -> None:
  target = {"tenant": CARBON_SCOPE.tenant.value, "publication": PUBLICATION.value}
  with database.transaction(CARBON_SCOPE) as connection:
    replaced_at = transaction_time(connection)
    assert (
      connection.execute(MARK_REPLACED, {**target, "replaced_at": replaced_at}).scalar_one()
      == replaced_at
    )
  with database.transaction(CARBON_SCOPE) as connection:
    assert (
      connection.execute(
        MARK_REPLACED, {**target, "replaced_at": replaced_at + timedelta(minutes=1)}
      ).all()
      == []
    )
  with database.transaction(CARBON_SCOPE) as connection:
    assert connection.execute(REPLACEMENT_MARKER, target).scalar_one() == replaced_at


@pytest.mark.parametrize("lifecycle", ["replaced", "withdrawn"])
def test_grant_issuance_requires_an_active_publication_and_projection(
  lifecycle: str, published: datetime, database: Database
) -> None:
  tenant = CARBON_SCOPE.tenant
  new_grant = GuestReviewLinkId("grl_inactive_publication")
  with database.transaction(CARBON_SCOPE) as connection:
    store = BoundSharingStore(connection)
    original = store.get_grant(tenant, PUBLICATION, GRANT)
    assert original is not None and original.revoked_at is None
    store.revoke_grants(tenant, PUBLICATION, GRANT)
    if lifecycle == "replaced":
      store.mark_replaced(tenant, PUBLICATION)
    else:
      assert ProjectionWriter(connection).withdraw(
        SOURCE, 1, withdrawn_at=transaction_time(connection)
      )

  with database.transaction(CARBON_SCOPE) as connection:
    store = BoundSharingStore(connection)
    # The original grant stays visible but revoked, so uniqueness cannot cause this denial.
    retired = store.get_grant(tenant, PUBLICATION, GRANT)
    assert retired is not None and retired.revoked_at is not None
    [publication] = store.list_publications(tenant)
    assert publication.replaced is (lifecycle == "replaced")
    approved = BoundApprovedShortlists(connection).get(SOURCE, 1)
    assert (approved is not None) is (lifecycle == "replaced")

  with (
    pytest.raises(ProgrammingError, match=r"row-level security.*sharing_grants"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    issued_at = transaction_time(connection)
    BoundSharingStore(connection).add_grant(
      tenant, PUBLICATION, new_grant, issued_at=issued_at, expires_at=issued_at + timedelta(days=1)
    )

  with database.transaction(CARBON_SCOPE) as connection:
    store = BoundSharingStore(connection)
    assert store.list_publications(tenant) == (publication,)
    assert store.get_grant(tenant, PUBLICATION, GRANT) == retired
    assert store.get_grant(tenant, PUBLICATION, new_grant) is None
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (1, 1, 0)


def test_exact_guest_cannot_redeem_a_past_expired_grant(
  carbon_publication: None, database: Database
) -> None:
  with database.transaction(CARBON_SCOPE) as connection:
    now = transaction_time(connection)
    BoundSharingStore(connection).add_grant(
      GUEST.tenant,
      PUBLICATION,
      GRANT,
      issued_at=now - timedelta(days=2),
      expires_at=now - timedelta(days=1),
    )
  with database.transaction(replace(GUEST, redeeming_grant=GRANT)) as connection:
    assert connection.execute(
      text("SELECT expires_at < CURRENT_TIMESTAMP FROM sharing_grants")
    ).scalar_one()
    assert connection.execute(REDEEM).scalar_one_or_none() is None
    grant = BoundSharingStore(connection).get_grant(GUEST.tenant, PUBLICATION, GRANT)
    assert grant is not None and grant.redeemed_at is None


def test_a_grant_with_less_than_one_second_left_stays_unspent(
  carbon_publication: None, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
  with database.transaction(CARBON_SCOPE) as connection:
    issued_at = transaction_time(connection)
    expires_at = issued_at.replace(microsecond=0) + timedelta(minutes=1)
    BoundSharingStore(connection).add_grant(
      GUEST.tenant, PUBLICATION, GRANT, issued_at=issued_at, expires_at=expires_at
    )

  # Set the sampled clock just across the rounding case without a wall-clock sleep.
  def sampled_time(_store: BoundSharingStore) -> datetime:
    return expires_at - timedelta(milliseconds=500)

  monkeypatch.setattr(BoundSharingStore, "now", sampled_time)

  result = SharingStore(database).redeem(Reviewer(GRANT, GUEST, expires_at), "s" * 43)

  assert result is RedeemFailure.expired
  with database.transaction(CARBON_SCOPE) as connection:
    grant = BoundSharingStore(connection).get_grant(GUEST.tenant, PUBLICATION, GRANT)
    assert grant is not None and grant.redeemed_at is None


def test_a_second_grant_requires_revocation_of_the_current_grant(
  published: datetime, database: Database
) -> None:
  second = GuestReviewLinkId("grl_second")
  with (
    pytest.raises(IntegrityError, match="sharing_one_unrevoked_grant"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    BoundSharingStore(connection).add_grant(
      GUEST.tenant,
      PUBLICATION,
      second,
      issued_at=published,
      expires_at=published + timedelta(days=1),
    )
  with database.transaction(CARBON_SCOPE) as connection:
    assert connection.execute(REVOKE).scalar_one() == GRANT.value
    issued = transaction_time(connection)
    store = BoundSharingStore(connection)
    store.add_grant(
      GUEST.tenant, PUBLICATION, second, issued_at=issued, expires_at=issued + timedelta(days=1)
    )
    grant = store.get_grant(GUEST.tenant, PUBLICATION, second)
    assert grant is not None and grant.revoked_at is None


def test_grant_expiration_cannot_exceed_72_hours(
  carbon_publication: None, database: Database
) -> None:
  with (
    pytest.raises(IntegrityError, match="sharing_grants_check"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    issued = transaction_time(connection)
    BoundSharingStore(connection).add_grant(
      GUEST.tenant,
      PUBLICATION,
      GRANT,
      issued_at=issued,
      expires_at=issued + timedelta(hours=72, seconds=1),
    )
  with database.transaction(CARBON_SCOPE) as connection:
    issued = transaction_time(connection)
    store = BoundSharingStore(connection)
    store.add_grant(
      GUEST.tenant, PUBLICATION, GRANT, issued_at=issued, expires_at=issued + timedelta(hours=72)
    )
    grant = store.get_grant(GUEST.tenant, PUBLICATION, GRANT)
    assert grant is not None and grant.expires_at - grant.issued_at == timedelta(hours=72)
