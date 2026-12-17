"""Persist the recruiter publication workflow and check each guest request against its grant."""

import secrets

from sqlalchemy import Connection

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists, ProjectionWriter
from talentflow.core.identity import GUEST_REVIEW_LINK_LIFETIME_MAX, ShortlistReviewer
from talentflow.core.sharing.events import (
  PUBLISH_TRIGGERS,
  LinkOutcome,
  RevokeReason,
  guest_link_opened,
  guest_link_revoked,
  shortlist_published,
)
from talentflow.core.sharing.workflow import (
  ChangeFailure,
  IssuedLink,
  OpenFailure,
  PublicationState,
  PublicationStatus,
  SharingAction,
)
from talentflow.core.telemetry import EventSink, TelemetryEvent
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
  """Each change and guest open emits its events only after its transaction commits."""

  def __init__(self, database: Database, events: EventSink) -> None:
    self._database = database
    self._events = events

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
      emitted: list[TelemetryEvent] = []
      result = _apply_change(
        connection, store, scope.tenant, actor, action, source, revision, prior_publication, emitted
      )
    for event in emitted:
      self._events.emit(event)
    return result

  def open(self, reviewer: ShortlistReviewer) -> tuple[PublishedCandidate, ...] | OpenFailure:
    """A revoked link reads as unavailable, so the guest learns no more than for a forged one."""
    scope = reviewer.scope
    with self._database.transaction(scope) as connection:
      opening = BoundSharingStore(connection).open_publication(scope, reviewer.link)
    if opening is None:
      return OpenFailure.unavailable
    self._events.emit(
      guest_link_opened(scope.tenant, opening.pod, reviewer.link, opening.outcome, opening.tier)
    )
    match opening.outcome:
      case LinkOutcome.shown:
        return opening.candidates
      case LinkOutcome.revoked:
        return OpenFailure.unavailable
      case LinkOutcome.expired:
        return OpenFailure.expired


def _apply_change(
  connection: Connection,
  store: BoundSharingStore,
  tenant: TenantId,
  actor: ActorId,
  action: SharingAction,
  source: SourceShortlistId,
  revision: int,
  prior_publication: ShortlistId | None,
  emitted: list[TelemetryEvent],
) -> IssuedLink | ChangeFailure | None:
  """Appends to `emitted` the events the caller emits once this transaction commits."""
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
    if link := store.revoke_grant(tenant, prior.publication):
      reason = RevokeReason.withdrawn if action == "withdraw" else RevokeReason.revoked
      emitted.append(guest_link_revoked(tenant, prior.pod, link, actor, reason, prior.tier))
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
    if link := store.revoke_grant(tenant, prior.publication):
      replaced = RevokeReason.replaced
      emitted.append(guest_link_revoked(tenant, prior.pod, link, actor, replaced, prior.tier))
  elif publications:
    return ChangeFailure.conflict

  now = store.now()
  publication = ShortlistId(f"shl_{secrets.token_hex(16)}")
  store.add_publication(approved, publication, actor=actor, published_at=now)
  link = GuestReviewLinkId(f"grl_{secrets.token_hex(16)}")
  expires_at = now + GUEST_REVIEW_LINK_LIFETIME_MAX
  store.add_grant(tenant, publication, link, issued_at=now, expires_at=expires_at)
  emitted.append(
    shortlist_published(
      tenant,
      approved.client_pod_id,
      publication,
      link,
      actor,
      tier=approved.confidentiality_tier,
      candidate_count=len(approved.candidates),
      trigger=PUBLISH_TRIGGERS[action],
    )
  )
  return IssuedLink(publication, link, now, expires_at)
