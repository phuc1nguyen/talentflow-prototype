"""The usage events 05 Guest Shortlist Links emits, each built after its write commits."""

from enum import StrEnum

from talentflow.core.telemetry import TelemetryEvent, TenantContext, UiTrigger
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  GuestReviewLinkId,
  ShortlistId,
  TenantId,
)


class RevokeReason(StrEnum):
  revoked = "revoked"
  withdrawn = "withdrawn"
  replaced = "replaced"


class LinkOutcome(StrEnum):
  shown = "shown"
  revoked = "revoked"
  expired = "expired"


PUBLISH_TRIGGERS = {
  "publish": UiTrigger("publish_shortlist"),
  "replace": UiTrigger("replace_shortlist"),
}
REVOKE_TRIGGERS = {
  RevokeReason.revoked: UiTrigger("revoke_link"),
  RevokeReason.withdrawn: UiTrigger("withdraw_shortlist"),
  RevokeReason.replaced: UiTrigger("replace_shortlist"),
}


def _context(tenant: TenantId, pod: ClientPodId | None) -> TenantContext:
  return TenantContext(tenant.ref, pod.ref if pod is not None else None)


def shortlist_published(
  tenant: TenantId,
  pod: ClientPodId | None,
  shortlist: ShortlistId,
  link: GuestReviewLinkId,
  actor: ActorId,
  *,
  highest_tier: ConfidentialityTier,
  candidate_count: int,
  trigger: UiTrigger,
) -> TelemetryEvent:
  return TelemetryEvent(
    "sharing.shortlist_published",
    _context(tenant, pod),
    {
      "shortlist": shortlist.ref,
      "guest_review_link": link.ref,
      "actor": actor.ref,
      "highest_tier": int(highest_tier),
      "candidate_count": candidate_count,
    },
    trigger,
  )


def guest_link_revoked(
  tenant: TenantId,
  pod: ClientPodId | None,
  link: GuestReviewLinkId,
  actor: ActorId,
  reason: RevokeReason,
) -> TelemetryEvent:
  return TelemetryEvent(
    "sharing.guest_link_revoked",
    _context(tenant, pod),
    {"guest_review_link": link.ref, "actor": actor.ref, "reason": reason},
    REVOKE_TRIGGERS[reason],
  )


def guest_link_opened(
  tenant: TenantId, pod: ClientPodId | None, link: GuestReviewLinkId, outcome: LinkOutcome
) -> TelemetryEvent:
  return TelemetryEvent(
    "sharing.guest_link_opened",
    _context(tenant, pod),
    {"guest_review_link": link.ref, "outcome": outcome},
  )
