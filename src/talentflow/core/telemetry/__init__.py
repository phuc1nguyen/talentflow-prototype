"""Telemetry, part of the shared kernel.

Owns the usage events every module emits to prove its impact. An event carries no raw personal
data by construction: a property value is a number, a boolean, an enum member or a `Ref`, never
free text.
"""

from talentflow.core.telemetry.model import (
  PropertyValue,
  Ref,
  RefKind,
  TelemetryEvent,
  TenantContext,
  UiTrigger,
)
from talentflow.core.telemetry.ports import EventSink

__all__ = [
  "EventSink",
  "PropertyValue",
  "Ref",
  "RefKind",
  "TelemetryEvent",
  "TenantContext",
  "UiTrigger",
]
