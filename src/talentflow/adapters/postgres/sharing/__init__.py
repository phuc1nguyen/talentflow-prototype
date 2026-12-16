"""Persist the recruiter publication workflow and check each guest request against its grant."""

import secrets

from sqlalchemy import Connection

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists, ProjectionWriter
from talentflow.core.identity import GUEST_REVIEW_LINK_LIFETIME_MAX, Reviewer
from talentflow.core.sharing.workflow import (
  ChangeFailure,
  IssuedLink,
  OpenFailure,
  PublicationState,
  PublicationStatus,
  SharingAction,
)
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  RecruiterScope,
  ShortlistId,
  SourceShortlistId,
  TenantId,
)

from .bound import BoundSharingStore as BoundSharingStore
from .bound import Publication, PublishedCandidate


class SharingStore:
  def __init__(self, database: Database) -> None:
    self._database = database

  def list_publications(self, scope: RecruiterScope) -> tuple[PublicationState, ...]:
    with self._database.transaction(scope) as connection:
      store = BoundSharingStore(connection)
      eligible = {
        (revision.source_shortlist_id, revision.revision)
        for revision in BoundApprovedShortlists(connection).list_available()
      }
      states: list[PublicationState] = []
      now = store.now()
      for saved in store.list_publications(scope.tenant):
        grant = store.get_grant(scope.tenant, saved.publication)
        status: PublicationStatus
        if saved.replaced:
          status = "replaced"
        elif (saved.source, saved.revision) not in eligible:
          status = "withdrawn"
        elif grant is None or grant.revoked_at is not None:
          status = "revoked"
        elif grant.expires_at <= now:
          status = "expired"
        else:
          status = "ready"
        states.append(PublicationState(saved.publication, saved.source, saved.revision, status))
      return tuple(states)

  def change(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    action: SharingAction,
    source: SourceShortlistId,
    revision: int,
    *,
    prior_publication: ShortlistId | None = None,
  ) -> IssuedLink | ChangeFailure | None:
    """Publish and replace return the new link; revoke and withdraw return None once done."""
    with self._database.transaction(scope) as connection:
      store = BoundSharingStore(connection)
      # Concurrent changes to one source lineage take turns, so it keeps one current publication.
      store.serialize(f"sharing.source:{scope.tenant.value}:{source.value}")
      return _apply_change(
        connection, store, scope.tenant, actor, action, source, revision, prior_publication
      )

  def open(self, reviewer: Reviewer) -> tuple[PublishedCandidate, ...] | OpenFailure:
    with self._database.transaction(reviewer.scope) as connection:
      return BoundSharingStore(connection).open_publication(reviewer.scope, reviewer.link)


def _apply_change(
  connection: Connection,
  store: BoundSharingStore,
  tenant: TenantId,
  actor: ActorId,
  action: SharingAction,
  source: SourceShortlistId,
  revision: int,
  prior_publication: ShortlistId | None,
) -> IssuedLink | ChangeFailure | None:
  publications = store.list_publications(tenant, source)
  prior: Publication | None = next(
    (entry for entry in publications if entry.publication == prior_publication), None
  )
  releases = BoundApprovedShortlists(connection)
  if action in ("revoke", "withdraw"):
    if prior is None or prior.revision != revision:
      return ChangeFailure.unavailable
    # A published revision that is no longer available was already withdrawn.
    withdrawing = releases.get_for_release(source, revision) if action == "withdraw" else None
    if withdrawing is not None:
      ProjectionWriter(connection).withdraw(
        source, revision, withdrawn_at=max(store.now(), withdrawing.approved_at)
      )
    store.revoke_grant(tenant, prior.publication)
    return None

  approved = releases.get_for_release(source, revision)
  if approved is None:
    return ChangeFailure.unavailable
  if action == "replace":
    if prior is None or prior.replaced or revision <= prior.revision:
      return ChangeFailure.unavailable
    if any(entry.revision == revision for entry in publications):
      return ChangeFailure.conflict
    store.mark_replaced(tenant, prior.publication)
    store.revoke_grant(tenant, prior.publication)
  elif publications:
    return ChangeFailure.conflict

  now = store.now()
  publication = ShortlistId(f"shl_{secrets.token_hex(16)}")
  store.add_publication(approved, publication, actor=actor, published_at=now)
  link = GuestReviewLinkId(f"grl_{secrets.token_hex(16)}")
  expires_at = now + GUEST_REVIEW_LINK_LIFETIME_MAX
  store.add_grant(tenant, publication, link, issued_at=now, expires_at=expires_at)
  return IssuedLink(publication, link, now, expires_at)
