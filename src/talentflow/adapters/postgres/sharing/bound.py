"""Persistence for immutable publication snapshots and their grants."""

from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict, cast

from sqlalchemy import Connection, and_, func, select

from talentflow.core.sharing.events import LinkOutcome
from talentflow.core.sharing.projection import ApprovedShortlist, GuestPage
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  GuestReviewLinkId,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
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
class PublishedCandidate:
  label: str
  pages: tuple[GuestPage, ...]


@dataclass(frozen=True)
class GrantState:
  link: GuestReviewLinkId
  issued_at: datetime
  expires_at: datetime
  revoked_at: datetime | None


@dataclass(frozen=True)
class Publication:
  publication: ShortlistId
  source: SourceShortlistId
  revision: int
  replaced: bool
  pod: ClientPodId | None
  tier: ConfidentialityTier


@dataclass(frozen=True)
class Opening:
  """What a guest request found: the pages only when `outcome` is shown."""

  pod: ClientPodId | None
  tier: ConfidentialityTier
  outcome: LinkOutcome
  candidates: tuple[PublishedCandidate, ...] = ()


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
      publications.c.client_pod_id,
      publications.c.confidentiality_tier,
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
        ClientPodId(row.client_pod_id) if row.client_pod_id is not None else None,
        ConfidentialityTier(row.confidentiality_tier),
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
    candidates: list[_CandidateRow] = [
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
        candidates=candidates,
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

  def get_grant(self, tenant: TenantId, publication: ShortlistId) -> GrantState | None:
    row = self._connection.execute(
      select(grants.c.id, grants.c.issued_at, grants.c.expires_at, grants.c.revoked_at).where(
        grants.c.tenant_id == tenant.value, grants.c.publication_id == publication.value
      )
    ).one_or_none()
    if row is None:
      return None
    return GrantState(GuestReviewLinkId(row.id), row.issued_at, row.expires_at, row.revoked_at)

  def revoke_grant(self, tenant: TenantId, publication: ShortlistId) -> GuestReviewLinkId | None:
    """The link this call revoked, or None when it was already revoked."""
    revoked = self._connection.execute(
      grants.update()
      .where(
        grants.c.tenant_id == tenant.value,
        grants.c.publication_id == publication.value,
        grants.c.revoked_at.is_(None),
      )
      .values(revoked_at=func.greatest(func.current_timestamp(), grants.c.issued_at))
      .returning(grants.c.id)
    ).scalar_one_or_none()
    return GuestReviewLinkId(revoked) if revoked is not None else None

  def open_publication(self, scope: ShortlistScope, link: GuestReviewLinkId) -> Opening | None:
    """Check the exact grant against the transaction clock in the statement that reads the pages.
    None when no publication in the scope has that grant."""
    row = self._connection.execute(
      select(
        publications.c.candidates,
        publications.c.client_pod_id,
        publications.c.confidentiality_tier,
        grants.c.revoked_at,
        (grants.c.expires_at > func.current_timestamp()).label("live"),
      )
      .join(
        grants,
        and_(
          grants.c.tenant_id == publications.c.tenant_id,
          grants.c.publication_id == publications.c.id,
        ),
      )
      .where(
        publications.c.tenant_id == scope.tenant.value,
        publications.c.id == scope.shortlist.value,
        grants.c.id == link.value,
      )
    ).one_or_none()
    if row is None:
      return None
    pod = ClientPodId(row.client_pod_id) if row.client_pod_id is not None else None
    tier = ConfidentialityTier(row.confidentiality_tier)
    if row.revoked_at is not None:
      return Opening(pod, tier, LinkOutcome.revoked)
    if not row.live:
      return Opening(pod, tier, LinkOutcome.expired)
    return Opening(
      pod,
      tier,
      LinkOutcome.shown,
      tuple(
        PublishedCandidate(
          candidate["label"],
          tuple(GuestPage(page["page_number"], page["text"]) for page in candidate["pages"]),
        )
        for candidate in cast(list[_CandidateRow], row.candidates)
      ),
    )
