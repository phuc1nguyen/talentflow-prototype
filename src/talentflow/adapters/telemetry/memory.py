"""Keeps the most recent telemetry events in memory, for tests and the live console."""

from collections import deque

from talentflow.core.telemetry import Ref, TelemetryEvent


class MemorySink:
  def __init__(self, capacity: int = 500) -> None:
    self.events: deque[TelemetryEvent] = deque(maxlen=capacity)

  def emit(self, event: TelemetryEvent) -> None:
    self.events.append(event)

  def recent(self, tenant: Ref, limit: int = 50) -> list[TelemetryEvent]:
    """The Tenant's newest events first: one Tenant never reads another's."""
    mine = [event for event in reversed(self.events) if event.tenant_context.tenant == tenant]
    return mine[:limit]
