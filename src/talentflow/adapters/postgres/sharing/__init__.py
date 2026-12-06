"""Persist the recruiter publication workflow and the guest's one-time exchange."""

import hashlib
import json
import secrets
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import Connection

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists import BoundApprovedShortlists, ProjectionWriter
from talentflow.core.identity import Reviewer
from talentflow.core.sharing.workflow import (
  ChangeFailure,
  IssueResult,
  PublicationState,
  PublicationStatus,
  RedeemedSession,
  RedeemFailure,
  SharingAction,
)
from talentflow.core.tenancy import (
  ActorId,
  GuestReviewLinkId,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
  TenantId,
)

from .bound import BoundSharingStore as BoundSharingStore
from .bound import GrantState as GrantState
from .bound import PacketCandidate as PacketCandidate
from .bound import Publication, RecordedOperation

GRANT_LIFETIME = timedelta(hours=24)
SESSION_LIFETIME = timedelta(minutes=15)


class _OperationAlreadyRecorded(Exception):
  """Roll back a conflicting change whose original operation is outside the current scope."""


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
        grant = store.latest_grant(scope.tenant, saved.publication, unrevoked=True)
        details = store.get_grant(scope.tenant, saved.publication, grant) if grant else None
        status: PublicationStatus
        if saved.replaced:
          status = "replaced"
        elif (saved.source, saved.revision) not in eligible:
          status = "withdrawn"
        elif details is None or details.revoked_at is not None:
          status = "revoked"
        elif details.expires_at <= now:
          status = "expired"
        elif details.redeemed_at is not None:
          status = "redeemed"
        else:
          status = "ready"
        states.append(
          PublicationState(saved.publication, saved.source, saved.revision, status, grant)
        )
      return tuple(states)

  def change(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    action: SharingAction,
    source: SourceShortlistId,
    revision: int,
    operation_key: str,
    *,
    prior_publication: ShortlistId | None = None,
    grant: GuestReviewLinkId | None = None,
  ) -> IssueResult | ChangeFailure:
    key_hash = _hash(operation_key)
    fingerprint = _hash(
      json.dumps(
        (
          action,
          source.value,
          revision,
          prior_publication.value if prior_publication else None,
          grant.value if grant else None,
        )
      )
    )
    tenant = scope.tenant
    try:
      with self._database.transaction(scope) as connection:
        store = BoundSharingStore(connection)
        # Operation keys and source lineages coordinate independent forms and concurrent requests.
        store.serialize(f"sharing.operation:{tenant.value}:{actor.value}:{key_hash}")
        recorded = store.get_operation(tenant, actor, key_hash)
        if recorded is not None:
          if recorded.fingerprint != fingerprint:
            return ChangeFailure.conflict
          return _operation_result(store, tenant, recorded, show_invite=False)

        store.serialize(f"sharing.source:{tenant.value}:{source.value}")
        result = _apply_change(
          connection, store, tenant, actor, action, source, revision, prior_publication, grant
        )
        if isinstance(result, ChangeFailure):
          return result
        publication, issued_grant = result
        recorded = RecordedOperation(fingerprint, publication, issued_grant)
        if not store.record_operation(tenant, actor, key_hash, recorded):
          raise _OperationAlreadyRecorded
        return _operation_result(
          store, tenant, recorded, show_invite=action in {"publish", "reissue", "replace"}
        )
    except _OperationAlreadyRecorded:
      return ChangeFailure.unavailable

  def redeem(self, reviewer: Reviewer, handle: str) -> RedeemedSession | RedeemFailure:
    scope = replace(reviewer.scope, redeeming_grant=reviewer.link)
    with self._database.transaction(scope) as connection:
      store = BoundSharingStore(connection)
      now = store.now()
      # Signed continuation times are whole seconds. Leave nearly expired grants unspent.
      next_second = now.replace(microsecond=0) + timedelta(seconds=1)
      grant_expires_at = store.consume_grant(scope, reviewer.link, usable_until=next_second)
      if grant_expires_at is None:
        grant = store.get_grant(scope.tenant, scope.shortlist, reviewer.link)
        if (
          grant is not None
          and grant.revoked_at is None
          and grant.redeemed_at is None
          and grant.expires_at < next_second
        ):
          return RedeemFailure.expired
        return RedeemFailure.unavailable
      expires_at = min(now + SESSION_LIFETIME, grant_expires_at)
      store.add_session(scope, reviewer.link, _hash(handle), expires_at)
      return RedeemedSession(now, expires_at)

  def read_session(self, scope: ShortlistScope, handle: str) -> tuple[PacketCandidate, ...] | None:
    with self._database.transaction(replace(scope, redeeming_grant=None)) as connection:
      return BoundSharingStore(connection).get_session_packet(scope, _hash(handle))

  def read_packet(self, scope: ShortlistScope) -> tuple[PacketCandidate, ...] | None:
    """Read a publication snapshot for persistence checks. Guest requests use read_session."""
    with self._database.transaction(scope) as connection:
      return BoundSharingStore(connection).get_packet(scope)


def _apply_change(
  connection: Connection,
  store: BoundSharingStore,
  tenant: TenantId,
  actor: ActorId,
  action: SharingAction,
  source: SourceShortlistId,
  revision: int,
  prior_publication: ShortlistId | None,
  grant: GuestReviewLinkId | None,
) -> tuple[ShortlistId, GuestReviewLinkId] | ChangeFailure:
  publications = store.list_publications(tenant, source)
  prior: Publication | None = next(
    (entry for entry in publications if entry.publication == prior_publication), None
  )
  if action == "replace":
    if prior is None or prior.replaced or revision <= prior.revision:
      return ChangeFailure.unavailable
  elif action != "publish" and (prior is None or prior.revision != revision):
    return ChangeFailure.unavailable

  if action == "revoke":
    if prior is None or grant is None or store.get_grant(tenant, prior.publication, grant) is None:
      return ChangeFailure.unavailable
    store.revoke_grants(tenant, prior.publication, grant)
    return prior.publication, grant

  approved = BoundApprovedShortlists(connection).get_for_release(source, revision)
  if approved is None:
    return ChangeFailure.unavailable

  now = store.now()
  if action == "withdraw":
    if prior is None:
      return ChangeFailure.unavailable
    latest_grant = store.latest_grant(tenant, prior.publication)
    if latest_grant is None:
      return ChangeFailure.unavailable
    if not ProjectionWriter(connection).withdraw(
      source, revision, withdrawn_at=max(now, approved.approved_at)
    ):
      return ChangeFailure.unavailable
    store.revoke_grants(tenant, prior.publication)
    return prior.publication, latest_grant

  if action == "reissue":
    if prior is None or prior.replaced:
      return ChangeFailure.unavailable
    store.revoke_grants(tenant, prior.publication)
    publication = prior.publication
  else:
    if any(entry.revision == revision for entry in publications):
      return ChangeFailure.conflict
    if action == "replace":
      if prior is None or prior.replaced:
        return ChangeFailure.unavailable
      store.mark_replaced(tenant, prior.publication)
      store.revoke_grants(tenant, prior.publication)
    elif any(not entry.replaced for entry in publications):
      return ChangeFailure.conflict
    publication = ShortlistId(f"shl_{secrets.token_hex(16)}")
    store.add_publication(approved, publication, actor=actor, published_at=now)

  issued_grant = GuestReviewLinkId(f"grl_{secrets.token_hex(16)}")
  store.add_grant(tenant, publication, issued_grant, issued_at=now, expires_at=now + GRANT_LIFETIME)
  return publication, issued_grant


def _operation_result(
  store: BoundSharingStore, tenant: TenantId, recorded: RecordedOperation, *, show_invite: bool
) -> IssueResult:
  state = store.get_grant(tenant, recorded.publication, recorded.grant)
  if state is None:
    raise RuntimeError("A stored sharing operation has no grant")
  return IssueResult(
    recorded.publication, recorded.grant, state.issued_at, state.expires_at, show_invite
  )


def _hash(value: str) -> str:
  return hashlib.sha256(value.encode()).hexdigest()
