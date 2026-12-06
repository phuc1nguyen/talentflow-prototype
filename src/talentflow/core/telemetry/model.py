"""The telemetry event: what happened, who triggered it, for which Tenant, measured how.

Every field is checked when the event is built, so an event that could carry a name, an email,
a phone number or a CV passage cannot exist. Strings appear only as checked identifiers.
"""

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

SCHEMA_VERSION = 1

# `screening.evaluation_scored`: the emitting module, then what happened in the past tense.
EVENT_NAME = re.compile(r"[a-z]+\.[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
# `retry_upload_button`: the UI control a person used.
TRIGGER = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
# `cand_01jd8x4r2k`: a known prefix naming the kind, an underscore, then the opaque id.
REFERENCE = re.compile(r"(?P<prefix>[a-z]+)_[a-z0-9][a-z0-9_]{0,63}")
PROPERTY_NAME = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")


class RefKind(StrEnum):
  """The kinds of thing an event may point at, by their id prefix. Added to, never renamed."""

  tenant = "ten"
  client_pod = "pod"
  requisition = "req"
  candidate = "cand"
  screening_run = "run"
  evaluation = "eval"
  shortlist = "shl"
  guest_review_link = "grl"
  job = "job"
  actor = "act"
  source_shortlist = "ssl"
  panel = "pan"
  rubric = "rub"
  interview = "int"
  scorecard = "scd"


@dataclass(frozen=True)
class Ref:
  """An opaque identifier such as `ten_silico` or `cand_01jd8x4r2k`. Never a name or a contact.

  The shape is checked, not the meaning: build a Ref from a stored id, never from a person's data.
  """

  value: str

  def __post_init__(self) -> None:
    match = REFERENCE.fullmatch(self.value)
    if match is None or match["prefix"] not in set(RefKind):
      kinds = ", ".join(f"{kind.value}_" for kind in RefKind)
      raise ValueError(f"A Ref is a lowercase id starting with one of {kinds}; got {self.value!r}")

  @property
  def kind(self) -> RefKind:
    return RefKind(self.value.split("_", 1)[0])


@dataclass(frozen=True)
class UiTrigger:
  """The UI control a person used to cause the event, such as `screen_run_button`."""

  value: str

  def __post_init__(self) -> None:
    if not TRIGGER.fullmatch(self.value):
      raise ValueError(f"A UI trigger is snake_case, got {self.value!r}")


@dataclass(frozen=True)
class TenantContext:
  """Which Tenant, and which Client Pod if any, the event happened in."""

  tenant: Ref
  pod: Ref | None = None


type PropertyValue = bool | int | float | StrEnum | Ref | None


def _check_property(name: str, value: object) -> None:
  if not PROPERTY_NAME.fullmatch(name):
    raise ValueError(f"A property name is snake_case with its unit as a suffix, got {name!r}")
  if isinstance(value, StrEnum | Ref | bool | int | float) or value is None:
    return
  raise TypeError(
    f"Property {name!r} is a {type(value).__name__}: use a number, a boolean, a StrEnum or a Ref,"
    " never free text"
  )


@dataclass(frozen=True)
class TelemetryEvent:
  """One usage event. Build it in the core; an EventSink writes it out."""

  event_name: str
  tenant_context: TenantContext
  properties: Mapping[str, PropertyValue] = field(default_factory=dict[str, PropertyValue])
  ui_trigger: UiTrigger | None = None
  event_id: uuid.UUID = field(default_factory=uuid.uuid7)
  occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))
  schema_version: int = SCHEMA_VERSION

  def __post_init__(self) -> None:
    if not EVENT_NAME.fullmatch(self.event_name):
      raise ValueError(f"An event name is `module.what_happened`, got {self.event_name!r}")
    for name, value in self.properties.items():
      _check_property(name, value)
