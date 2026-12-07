"""Transaction-bound projection access for fixture approval, live approval and release."""

from dataclasses import replace
from datetime import datetime

from sqlalchemy import ColumnElement, Connection, RowMapping, select, update
from sqlalchemy.dialects.postgresql import insert

from talentflow.adapters.postgres import Database
from talentflow.core.tenancy import RecruiterScope, SourceShortlistId

from .preparation import ApprovedShortlist, from_record, to_record
from .tables import approved_shortlist_revisions as revisions


class BoundApprovedShortlists:
  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def list_available(self) -> tuple[ApprovedShortlist, ...]:
    rows = self._connection.execute(
      select(revisions)
      .where(revisions.c.withdrawn_at.is_(None))
      .order_by(
        revisions.c.approved_at.desc(), revisions.c.source_shortlist_id, revisions.c.revision
      )
    ).mappings()
    return tuple(from_record(row) for row in rows)

  def get(self, source_shortlist_id: SourceShortlistId, revision: int) -> ApprovedShortlist | None:
    return self._get(source_shortlist_id, revision, lock=False)

  def get_for_release(
    self, source_shortlist_id: SourceShortlistId, revision: int
  ) -> ApprovedShortlist | None:
    """Check current eligibility and hold the row until the release transaction finishes."""
    return self._get(source_shortlist_id, revision, lock=True)

  def _get(
    self, source_shortlist_id: SourceShortlistId, revision: int, *, lock: bool
  ) -> ApprovedShortlist | None:
    query = select(revisions).where(
      *_key(source_shortlist_id, revision), revisions.c.withdrawn_at.is_(None)
    )
    if lock:
      query = query.with_for_update(key_share=True)
    row = self._connection.execute(query).mappings().one_or_none()
    return from_record(row) if row else None


class PostgresApprovedShortlists:
  def __init__(self, database: Database) -> None:
    self._database = database

  def list_available(self, scope: RecruiterScope) -> tuple[ApprovedShortlist, ...]:
    with self._database.transaction(scope) as connection:
      return BoundApprovedShortlists(connection).list_available()

  def get(
    self, scope: RecruiterScope, source_shortlist_id: SourceShortlistId, revision: int
  ) -> ApprovedShortlist | None:
    with self._database.transaction(scope) as connection:
      return BoundApprovedShortlists(connection).get(source_shortlist_id, revision)


class ProjectionWriter:
  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def recorded(
    self, source_shortlist_id: SourceShortlistId, revision: int
  ) -> ApprovedShortlist | None:
    """Find the exact immutable record, including a withdrawn revision, for approval retries."""
    row = (
      self._connection.execute(select(revisions).where(*_key(source_shortlist_id, revision)))
      .mappings()
      .one_or_none()
    )
    return from_record(row) if row is not None else None

  def insert(self, approved: ApprovedShortlist) -> None:
    """Insert a new immutable revision using the caller's approval transaction."""
    self._connection.execute(insert(revisions).values(**to_record(approved)))

  def withdraw(
    self, source_shortlist_id: SourceShortlistId, revision: int, *, withdrawn_at: datetime
  ) -> bool:
    """Withdraw a revision using the caller's grant-invalidation transaction."""
    row = self._connection.execute(
      update(revisions)
      .where(*_key(source_shortlist_id, revision), revisions.c.withdrawn_at.is_(None))
      .values(withdrawn_at=withdrawn_at)
      .returning(revisions.c.revision)
    ).one_or_none()
    return row is not None

  def seed(
    self,
    approved: ApprovedShortlist,
    *,
    withdrawn_at: datetime | None = None,
    preserve_observed_approval_time: bool = False,
  ) -> None:
    """Install a fixture once and preserve later lifecycle changes on repeat."""
    result = self._connection.execute(
      insert(revisions)
      .values(**to_record(approved), withdrawn_at=withdrawn_at)
      .on_conflict_do_nothing(index_elements=list(revisions.primary_key.columns))
      .returning(revisions.c.revision)
    ).one_or_none()
    if result is not None:
      return

    row: RowMapping | None = (
      self._connection.execute(
        select(revisions).where(*_key(approved.source_shortlist_id, approved.revision))
      )
      .mappings()
      .one_or_none()
    )
    if row is not None:
      stored = from_record(row)
      if preserve_observed_approval_time:
        approved = replace(approved, approved_at=stored.approved_at)
      if stored == approved and (withdrawn_at is None or row["withdrawn_at"] == withdrawn_at):
        return
    raise ValueError("The stored fixture revision conflicts with the current seed")


def _key(
  source_shortlist_id: SourceShortlistId, revision: int
) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
  # The transaction RLS filters Tenant; ids may independently recur in other Tenants.
  return (
    revisions.c.source_shortlist_id == source_shortlist_id.value,
    revisions.c.revision == revision,
  )
