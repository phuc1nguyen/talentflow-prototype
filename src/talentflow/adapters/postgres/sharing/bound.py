"""Persistence for immutable publication snapshots and grant state."""

from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict, cast

from sqlalchemy import Connection, and_, func, select
from sqlalchemy.dialects.postgresql import insert

from talentflow.core.sharing.projection import ApprovedShortlist, GuestPage
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
  TenantId,
)

from .tables import grants, operations, publications, sessions


class _PageRow(TypedDict):
  page_number: int
  text: str


class _CandidateRow(TypedDict):
  label: str
  pages: list[_PageRow]


@dataclass(frozen=True)
class PacketCandidate:
  label: str
  pages: tuple[GuestPage, ...]


@dataclass(frozen=True)
class GrantState:
  issued_at: datetime
  expires_at: datetime
  redeemed_at: datetime | None
  revoked_at: datetime | None


@dataclass(frozen=True)
class Publication:
  publication: ShortlistId
  source: SourceShortlistId
  revision: int
  replaced: bool


@dataclass(frozen=True)
class RecordedOperation:
  fingerprint: str
  publication: ShortlistId
  grant: GuestReviewLinkId


class BoundSharingStore:
  """Use the caller's scoped connection to commit projection checks and sharing writes together."""

  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def now(self) -> datetime:
    return cast(datetime, self._connection.scalar(select(func.current_timestamp())))

  def serialize(self, key: str) -> None:
    self._connection.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))

  def list_publications(
    self, tenant: TenantId, source: SourceShortlistId | None = None
  ) -> tuple[Publication, ...]:
    query = select(
      publications.c.id,
      publications.c.source_shortlist_id,
      publications.c.revision,
      publications.c.replaced_at,
    ).where(publications.c.tenant_id == tenant.value)
    if source is not None:
      query = query.where(publications.c.source_shortlist_id == source.value)
    rows = self._connection.execute(
      query.order_by(publications.c.published_at.desc(), publications.c.id)
    )
    return tuple(
      Publication(
        ShortlistId(row.id),
        SourceShortlistId(row.source_shortlist_id),
        row.revision,
        row.replaced_at is not None,
      )
      for row in rows
    )

  def add_publication(
    self,
    revision: ApprovedShortlist,
    publication: ShortlistId,
    *,
    actor: ActorId,
    published_at: datetime,
  ) -> None:
    """Copy the exact guest pages from a release-ready revision locked by the caller."""
    packet: list[_CandidateRow] = [
      {
        "label": candidate.label,
        "pages": [{"page_number": page.page_number, "text": page.text} for page in candidate.pages],
      }
      for candidate in revision.candidates
    ]
    self._connection.execute(
      publications.insert().values(
        tenant_id=revision.tenant_id.value,
        id=publication.value,
        source_shortlist_id=revision.source_shortlist_id.value,
        revision=revision.revision,
        client_pod_id=revision.client_pod_id.value if revision.client_pod_id is not None else None,
        confidentiality_tier=int(revision.confidentiality_tier),
        published_by_actor_id=actor.value,
        published_at=published_at,
        packet=packet,
      )
    )

  def mark_replaced(self, tenant: TenantId, publication: ShortlistId) -> None:
    self._connection.execute(
      publications.update()
      .where(
        publications.c.tenant_id == tenant.value,
        publications.c.id == publication.value,
        publications.c.replaced_at.is_(None),
      )
      .values(replaced_at=func.greatest(func.current_timestamp(), publications.c.published_at))
    )

  def add_grant(
    self,
    tenant: TenantId,
    publication: ShortlistId,
    grant: GuestReviewLinkId,
    *,
    issued_at: datetime,
    expires_at: datetime,
  ) -> None:
    self._connection.execute(
      grants.insert().values(
        tenant_id=tenant.value,
        publication_id=publication.value,
        id=grant.value,
        issued_at=issued_at,
        expires_at=expires_at,
      )
    )

  def get_grant(
    self, tenant: TenantId, publication: ShortlistId, grant: GuestReviewLinkId
  ) -> GrantState | None:
    row = self._connection.execute(
      select(
        grants.c.issued_at, grants.c.expires_at, grants.c.redeemed_at, grants.c.revoked_at
      ).where(
        grants.c.tenant_id == tenant.value,
        grants.c.publication_id == publication.value,
        grants.c.id == grant.value,
      )
    ).one_or_none()
    if row is None:
      return None
    return GrantState(row.issued_at, row.expires_at, row.redeemed_at, row.revoked_at)

  def latest_grant(
    self, tenant: TenantId, publication: ShortlistId, *, unrevoked: bool = False
  ) -> GuestReviewLinkId | None:
    query = select(grants.c.id).where(
      grants.c.tenant_id == tenant.value, grants.c.publication_id == publication.value
    )
    if unrevoked:
      query = query.where(grants.c.revoked_at.is_(None))
    value = self._connection.scalar(query.order_by(grants.c.issued_at.desc(), grants.c.id).limit(1))
    return GuestReviewLinkId(str(value)) if value is not None else None

  def revoke_grants(
    self, tenant: TenantId, publication: ShortlistId, grant: GuestReviewLinkId | None = None
  ) -> None:
    query = grants.update().where(
      grants.c.tenant_id == tenant.value,
      grants.c.publication_id == publication.value,
      grants.c.revoked_at.is_(None),
    )
    if grant is not None:
      query = query.where(grants.c.id == grant.value)
    # A redemption that commits while this update waits may have a later transaction time.
    self._connection.execute(
      query.values(
        revoked_at=func.greatest(func.current_timestamp(), grants.c.issued_at, grants.c.redeemed_at)
      )
    )

  def get_operation(
    self, tenant: TenantId, actor: ActorId, key_hash: str
  ) -> RecordedOperation | None:
    row = self._connection.execute(
      select(operations.c.fingerprint, operations.c.publication_id, operations.c.grant_id).where(
        operations.c.tenant_id == tenant.value,
        operations.c.actor_id == actor.value,
        operations.c.operation_key_hash == key_hash,
      )
    ).one_or_none()
    if row is None:
      return None
    return RecordedOperation(
      row.fingerprint, ShortlistId(row.publication_id), GuestReviewLinkId(row.grant_id)
    )

  def record_operation(
    self, tenant: TenantId, actor: ActorId, key_hash: str, result: RecordedOperation
  ) -> bool:
    written = self._connection.execute(
      insert(operations)
      .values(
        tenant_id=tenant.value,
        actor_id=actor.value,
        operation_key_hash=key_hash,
        publication_id=result.publication.value,
        grant_id=result.grant.value,
        fingerprint=result.fingerprint,
      )
      .on_conflict_do_nothing(index_elements=list(operations.primary_key.columns))
      .returning(operations.c.operation_key_hash)
    ).scalar_one_or_none()
    return written is not None

  def consume_grant(
    self, scope: ShortlistScope, grant: GuestReviewLinkId, *, usable_until: datetime
  ) -> datetime | None:
    now = func.current_timestamp()
    return self._connection.execute(
      grants.update()
      .where(
        grants.c.tenant_id == scope.tenant.value,
        grants.c.publication_id == scope.shortlist.value,
        grants.c.id == grant.value,
        grants.c.redeemed_at.is_(None),
        grants.c.revoked_at.is_(None),
        grants.c.issued_at <= now,
        grants.c.expires_at >= usable_until,
      )
      .values(redeemed_at=now)
      .returning(grants.c.expires_at)
    ).scalar_one_or_none()

  def add_session(
    self, scope: ShortlistScope, grant: GuestReviewLinkId, handle_hash: str, expires_at: datetime
  ) -> None:
    self._connection.execute(
      sessions.insert().values(
        tenant_id=scope.tenant.value,
        publication_id=scope.shortlist.value,
        grant_id=grant.value,
        handle_hash=handle_hash,
        expires_at=expires_at,
      )
    )

  def get_session_packet(
    self, scope: ShortlistScope, handle_hash: str
  ) -> tuple[PacketCandidate, ...] | None:
    # One statement checks the durable session and grant under RLS and reads the packet.
    row = self._connection.execute(
      select(publications.c.packet)
      .join(
        sessions,
        and_(
          sessions.c.tenant_id == publications.c.tenant_id,
          sessions.c.publication_id == publications.c.id,
        ),
      )
      .where(
        publications.c.tenant_id == scope.tenant.value,
        publications.c.id == scope.shortlist.value,
        sessions.c.handle_hash == handle_hash,
      )
    ).one_or_none()
    return _decode_packet(row.packet) if row is not None else None

  def get_packet(self, scope: ShortlistScope) -> tuple[PacketCandidate, ...] | None:
    """Read a snapshot after the caller has established a current grant and session."""
    row = self._connection.execute(
      select(publications.c.packet).where(
        publications.c.tenant_id == scope.tenant.value,
        publications.c.id == scope.shortlist.value,
      )
    ).one_or_none()
    if row is None:
      return None
    return _decode_packet(row.packet)


def _decode_packet(packet: object) -> tuple[PacketCandidate, ...]:
  return tuple(
    PacketCandidate(
      candidate["label"],
      tuple(GuestPage(page["page_number"], page["text"]) for page in candidate["pages"]),
    )
    for candidate in cast(list[_CandidateRow], packet)
  )
