"""The usage events 07 Blind Scorecards emits, each built after its write commits.

None carries a Reviewer label, a reason or a rating: only ids, counts, durations and enums.
"""

from datetime import datetime

from talentflow.core.telemetry import TelemetryEvent, TenantContext, UiTrigger
from talentflow.core.tenancy import (
  ActorId,
  AssignmentId,
  ClientPodId,
  ConfidentialityTier,
  RequisitionId,
  TenantId,
)

from .model import Debrief, PanelId, Reveal, RevealCause

CREATE_PANEL = UiTrigger("create_panel")
SUBMIT_SCORECARD = UiTrigger("submit_scorecard")
REVEAL_TRIGGERS = {
  RevealCause.all_submitted: SUBMIT_SCORECARD,
  RevealCause.closed: UiTrigger("close_panel"),
}
RECORD_DEBRIEF = UiTrigger("record_debrief")


def _context(tenant: TenantId, pod: ClientPodId | None) -> TenantContext:
  return TenantContext(tenant.ref, pod.ref if pod is not None else None)


def panel_created(
  tenant: TenantId,
  pod: ClientPodId | None,
  panel: PanelId,
  requisition: RequisitionId,
  actor: ActorId,
  *,
  tier: ConfidentialityTier,
  assigned_count: int,
) -> TelemetryEvent:
  return TelemetryEvent(
    "scorecards.panel_created",
    _context(tenant, pod),
    {
      "panel": panel.ref,
      "requisition": requisition.ref,
      "actor": actor.ref,
      "assigned_count": assigned_count,
      "confidentiality_tier": int(tier),
    },
    CREATE_PANEL,
  )


def scorecard_submitted(
  tenant: TenantId,
  pod: ClientPodId | None,
  panel: PanelId,
  assignment: AssignmentId,
  *,
  tier: ConfidentialityTier,
  created_at: datetime,
  submitted_at: datetime,
) -> TelemetryEvent:
  """`duration_sec` runs from the Panel's creation to this Scorecard."""
  return TelemetryEvent(
    "scorecards.scorecard_submitted",
    _context(tenant, pod),
    {
      "panel": panel.ref,
      "assignment": assignment.ref,
      "duration_sec": (submitted_at - created_at).total_seconds(),
      "confidentiality_tier": int(tier),
    },
    SUBMIT_SCORECARD,
  )


def panel_revealed(
  tenant: TenantId,
  pod: ClientPodId | None,
  panel: PanelId,
  reveal: Reveal,
  *,
  tier: ConfidentialityTier,
  created_at: datetime,
  submitted_count: int,
  did_not_submit_count: int,
) -> TelemetryEvent:
  """`duration_sec` is the Candidate's feedback wait: the Panel's creation to its Reveal."""
  return TelemetryEvent(
    "scorecards.panel_revealed",
    _context(tenant, pod),
    {
      "panel": panel.ref,
      "cause": reveal.cause,
      "submitted_count": submitted_count,
      "did_not_submit_count": did_not_submit_count,
      "duration_sec": (reveal.at - created_at).total_seconds(),
      "confidentiality_tier": int(tier),
    },
    REVEAL_TRIGGERS[reveal.cause],
  )


def debrief_recorded(
  tenant: TenantId,
  pod: ClientPodId | None,
  panel: PanelId,
  debrief: Debrief,
  tier: ConfidentialityTier,
) -> TelemetryEvent:
  return TelemetryEvent(
    "scorecards.debrief_recorded",
    _context(tenant, pod),
    {
      "panel": panel.ref,
      "debrief": debrief.id.ref,
      "actor": debrief.actor.ref,
      "decision": debrief.decision,
      "supersedes": debrief.supersedes is not None,
      "confidentiality_tier": int(tier),
    },
    RECORD_DEBRIEF,
  )
