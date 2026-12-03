"""The port every module emits telemetry through."""

from typing import Protocol

from talentflow.core.telemetry.model import TelemetryEvent


class EventSink(Protocol):
  def emit(self, event: TelemetryEvent) -> None:
    """Record one event. Must not raise: telemetry never fails the work it describes."""
    ...
