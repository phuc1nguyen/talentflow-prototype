"""Persistence for immutable publication snapshots and grant state."""

from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict, cast

from sqlalchemy import Connection, select

from talentflow.adapters.postgres import Database
from talentflow.core.sharing.projection import ApprovedShortlist, GuestPage
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

from .tables import grants, publications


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


class BoundSharingStore:
  """Use the caller's scoped connection to commit projection checks and sharing writes together."""

  def __init__(self, connection: Connection) -> None:
    self._connection = connection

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
    return tuple(
      PacketCandidate(
        candidate["label"],
        tuple(GuestPage(page["page_number"], page["text"]) for page in candidate["pages"]),
      )
      for candidate in cast(list[_CandidateRow], row.packet)
    )


class SharingStore:
  def __init__(self, database: Database) -> None:
    self._database = database

  def read_packet(self, scope: ShortlistScope) -> tuple[PacketCandidate, ...] | None:
    with self._database.transaction(scope) as connection:
      return BoundSharingStore(connection).get_packet(scope)
