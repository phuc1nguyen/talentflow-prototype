"""Writes each telemetry event as one JSON line, for log collection and the live console."""

import json
import logging
import sys
from enum import StrEnum
from typing import TextIO

from talentflow.core.telemetry import PropertyValue, Ref, TelemetryEvent

logger = logging.getLogger(__name__)

type JsonValue = bool | int | float | str | None


def property_json(value: PropertyValue) -> JsonValue:
  if isinstance(value, Ref):
    return value.value
  if isinstance(value, StrEnum):
    return value.value
  return value


def event_json(event: TelemetryEvent) -> dict[str, object]:
  context = event.tenant_context
  return {
    "event_name": event.event_name,
    "ui_trigger": event.ui_trigger.value if event.ui_trigger else None,
    "tenant_context": {
      "tenant": context.tenant.value,
      "pod": context.pod.value if context.pod else None,
    },
    "properties": {name: property_json(value) for name, value in event.properties.items()},
    "event_id": str(event.event_id),
    "occurred_at": event.occurred_at.isoformat(),
    "schema_version": event.schema_version,
  }


class JsonLinesSink:
  def __init__(self, stream: TextIO = sys.stdout) -> None:
    self.stream = stream

  def emit(self, event: TelemetryEvent) -> None:
    try:
      self.stream.write(json.dumps(event_json(event), separators=(",", ":")) + "\n")
      self.stream.flush()
    except OSError, ValueError:
      logger.exception("telemetry event dropped", extra={"event_name": event.event_name})
