"""Keeps a failing sink from failing the work its events describe."""

import logging

from talentflow.core.telemetry import EventSink, TelemetryEvent

logger = logging.getLogger(__name__)


class GuardedSink:
  def __init__(self, sink: EventSink) -> None:
    self._sink = sink

  def emit(self, event: TelemetryEvent) -> None:
    try:
      self._sink.emit(event)
    except Exception:
      logger.exception("telemetry event dropped", extra={"event_name": event.event_name})
