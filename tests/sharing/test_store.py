"""Publication storage uses the same non-owner login as the demo."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from support import ACTORS, OTHER_POD, Postgres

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
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.identity import Reviewer
from talentflow.core.sharing.projection import ApprovedShortlist
from talentflow.core.sharing.workflow import OpenFailure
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
SILICO_OTHER_PUBLICATION = ShortlistId("shl_silico_other_publication")
SILICO_GRANT = GuestReviewLinkId("grl_silico_reference")
SILICO_ACTOR = ACTORS["SI_RECRUITER"].actor_id
SILICO_SOURCE = SourceShortlistId("ssl_7f2pk4x8")
SILICO_OTHER_SOURCE = SourceShortlistId("ssl_6b3zr7j2")

REVOKE = text("UPDATE sharing_grants SET revoked_at = CURRENT_TIMESTAMP RETURNING id")
SHARING_COUNTS = text("""
  SELECT (SELECT count(*) FROM sharing_publications), (SELECT count(*) FROM sharing_grants)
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
    store.add_publication(other, SILICO_OTHER_PUBLICATION, actor=SILICO_ACTOR, published_at=issued)
    store.add_grant(
      REFERENCE_SCOPE.tenant,
      SILICO_PUBLICATION,
      SILICO_GRANT,
      issued_at=issued,
      expires_at=issued + timedelta(days=1),
    )


def test_a_fresh_store_opens_only_the_saved_redacted_publication_for_its_grant(
  published: datetime, postgres: Postgres
) -> None:
  reopened = Database(postgres.app_url)
  expires_at = published + timedelta(days=1)
  try:
    store = SharingStore(reopened, MemorySink())
    shared = store.open(Reviewer(GRANT, GUEST, expires_at))
    assert isinstance(shared, tuple)
    [candidate] = shared
    assert candidate.label == "Candidate A"
    assert candidate.pages[-1].text.endswith("Carbon panel access control")
    assert "cand_6j8pz5m4" not in repr(shared)
    assert "cv-marker@bp02.invalid" not in repr(shared)
    for wrong in (
      Reviewer(GuestReviewLinkId("grl_other"), GUEST, expires_at),
      Reviewer(GRANT, replace(GUEST, shortlist=ShortlistId("shl_other")), expires_at),
      Reviewer(GRANT, replace(GUEST, tenant=TenantId("ten_silico")), expires_at),
    ):
      assert store.open(wrong) is OpenFailure.unavailable
    with reopened.transaction(GUEST) as connection:
      grant = BoundSharingStore(connection).get_grant(GUEST.tenant, PUBLICATION)
      assert grant is not None
      assert grant.link == GRANT and grant.issued_at == published and grant.revoked_at is None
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


def test_revocation_and_expiry_close_the_publication_on_the_next_open(
  carbon_publication: None, database: Database, postgres: Postgres
) -> None:
  with database.transaction(CARBON_SCOPE) as connection:
    issued = transaction_time(connection)
    BoundSharingStore(connection).add_grant(
      GUEST.tenant, PUBLICATION, GRANT, issued_at=issued, expires_at=issued + timedelta(hours=1)
    )
  store = SharingStore(database, MemorySink())
  reviewer = Reviewer(GRANT, GUEST, issued + timedelta(hours=1))
  assert isinstance(store.open(reviewer), tuple)
  with database.transaction(GUEST) as connection:
    assert connection.execute(REVOKE).scalar_one_or_none() is None
  assert isinstance(store.open(reviewer), tuple)

  with postgres.bypassing_rls() as connection:
    connection.execute(text("UPDATE sharing_grants SET expires_at = CURRENT_TIMESTAMP"))
  assert store.open(reviewer) is OpenFailure.expired
  with database.transaction(CARBON_SCOPE) as connection:
    BoundSharingStore(connection).revoke_grant(GUEST.tenant, PUBLICATION)
  assert store.open(reviewer) is OpenFailure.unavailable


def test_app_cannot_edit_or_replace_a_publication_snapshot(
  published: datetime, database: Database
) -> None:
  with (
    pytest.raises(ProgrammingError, match="permission denied"),
    database.transaction(CARBON_SCOPE) as connection,
  ):
    connection.execute(text("UPDATE sharing_publications SET candidates = '[]'::jsonb"))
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


def test_silico_recruiter_can_load_the_published_revision_and_grant(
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
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (2, 1)
    grant = BoundSharingStore(connection).get_grant(REFERENCE_SCOPE.tenant, SILICO_PUBLICATION)
    assert grant is not None and grant.link == SILICO_GRANT


@pytest.mark.parametrize("alias", ["SI_RECRUITER_OTHER_POD", "SI_NO_POD"])
def test_other_silico_scopes_cannot_read_or_change_reference_sharing_state(
  alias: str, silico_published: None, database: Database
) -> None:
  actor = ACTORS[alias]
  scope = actor.scope
  assert isinstance(scope, RecruiterScope)
  with database.transaction(scope) as connection:
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (0, 0)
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
      SILICO_OTHER_PUBLICATION,
      GuestReviewLinkId("grl_trial"),
      issued_at=issued,
      expires_at=issued + timedelta(days=1),
    )

  with database.transaction(REFERENCE_SCOPE) as connection:
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (2, 1)
    assert connection.execute(REVOKE).scalar_one() == SILICO_GRANT.value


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
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (0, 0)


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
    original = store.get_grant(tenant, PUBLICATION)
    assert original is not None and original.revoked_at is None
    store.revoke_grant(tenant, PUBLICATION)
    if lifecycle == "replaced":
      store.mark_replaced(tenant, PUBLICATION)
    else:
      assert ProjectionWriter(connection).withdraw(
        SOURCE, 1, withdrawn_at=transaction_time(connection)
      )

  with database.transaction(CARBON_SCOPE) as connection:
    store = BoundSharingStore(connection)
    retired = store.get_grant(tenant, PUBLICATION)
    assert retired is not None and retired.revoked_at is not None
    [publication] = store.list_publications(tenant)
    assert publication.replaced is (lifecycle == "replaced")
    approved = BoundApprovedShortlists(connection).get(SOURCE, 1)
    assert (approved is not None) is (lifecycle == "replaced")

  # Row-level security refuses the insert before the one-grant constraint is checked.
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
    assert store.get_grant(tenant, PUBLICATION) == retired
    assert tuple(connection.execute(SHARING_COUNTS).one()) == (1, 1)


def test_a_publication_has_exactly_one_grant(published: datetime, database: Database) -> None:
  second = GuestReviewLinkId("grl_second")
  with database.transaction(CARBON_SCOPE) as connection:
    assert connection.execute(REVOKE).scalar_one() == GRANT.value
  with (
    pytest.raises(IntegrityError, match="sharing_one_grant_per_publication"),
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
    grant = BoundSharingStore(connection).get_grant(GUEST.tenant, PUBLICATION)
    assert grant is not None and grant.link == GRANT and grant.revoked_at is not None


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
    grant = store.get_grant(GUEST.tenant, PUBLICATION)
    assert grant is not None and grant.expires_at - grant.issued_at == timedelta(hours=72)
