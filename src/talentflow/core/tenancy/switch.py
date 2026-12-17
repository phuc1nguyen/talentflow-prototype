"""The AI scoring switch: one per Tenant, on by default, turned off and on by the Tenant's Admin.

While it is off, the screening worker sends that Tenant's jobs to manual triage without Redaction
or a model call. Every switch is a `tenancy.ai_scoring_switched` event.
"""

from typing import Protocol

from talentflow.core.telemetry import TelemetryEvent, TenantContext, UiTrigger
from talentflow.core.tenancy.model import ActorId, AdminScope, Scope

SWITCH_AI_SCORING = UiTrigger("switch_ai_scoring")


def ai_scoring_switched(scope: AdminScope, actor: ActorId, enabled: bool) -> TelemetryEvent:
  return TelemetryEvent(
    "tenancy.ai_scoring_switched",
    TenantContext(scope.tenant.ref),
    {"actor": actor.ref, "enabled": enabled},
    SWITCH_AI_SCORING,
  )


class AiScoringSwitch(Protocol):
  def enabled(self, scope: Scope) -> bool:
    """Whether the Tenant of `scope` scores CVs with AI; False when it cannot be read."""
    ...

  def switch(self, scope: AdminScope, actor: ActorId, enabled: bool) -> bool:
    """Set the Admin's Tenant's switch. True when it changed, and only then emits
    `tenancy.ai_scoring_switched` once the change commits."""
    ...
