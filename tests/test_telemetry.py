import io
import json
from enum import StrEnum

import pytest

from talentflow.adapters.telemetry.json_lines import JsonLinesSink
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.telemetry import Ref, RefKind, TelemetryEvent, TenantContext, UiTrigger

SILICO = TenantContext(tenant=Ref("ten_silico"), pod=Ref("pod_us_fintech"))


class Outcome(StrEnum):
  scored = "scored"


def scored(*, tenant: TenantContext = SILICO, **properties: object) -> TelemetryEvent:
  return TelemetryEvent(
    event_name="screening.evaluation_scored",
    tenant_context=tenant,
    ui_trigger=UiTrigger("screen_run_button"),
    properties={
      "candidate": Ref("cand_01jd8x4r2k"),
      "outcome": Outcome.scored,
      "latency_ms": 412,
      "token_cost_usd": 0.0047,
      "cache_hit": False,
      **properties,  # pyright: ignore[reportArgumentType]
    },
  )


@pytest.mark.parametrize(
  "raw",
  ["Nguyen Van An", "an.nguyen@example.com", "0912345678", "Led the payments team at page 3"],
)
def test_free_text_cannot_be_a_property(raw: str) -> None:
  with pytest.raises(TypeError, match="never free text"):
    scored(note=raw)


@pytest.mark.parametrize(
  "value", ["0912345678", "an.nguyen@example.com", "Nguyen Van An", "nguyen_van_an", "CAND_01"]
)
def test_a_ref_rejects_anything_but_a_known_kind_of_id(value: str) -> None:
  with pytest.raises(ValueError, match="A Ref is"):
    Ref(value)


def test_a_ref_knows_its_kind() -> None:
  assert Ref("pod_us_fintech").kind is RefKind.client_pod


@pytest.mark.parametrize("name", ["evaluation_scored", "Screening.Scored", "screening.scored now"])
def test_an_event_name_is_module_then_what_happened(name: str) -> None:
  with pytest.raises(ValueError, match="what_happened"):
    TelemetryEvent(event_name=name, tenant_context=SILICO)


def test_a_property_name_is_snake_case() -> None:
  with pytest.raises(ValueError, match="snake_case"):
    scored(latencyMs=412)


def test_the_json_line_carries_the_schema_and_no_free_text() -> None:
  stream = io.StringIO()

  JsonLinesSink(stream).emit(scored())

  line = json.loads(stream.getvalue())
  assert line["event_name"] == "screening.evaluation_scored"
  assert line["ui_trigger"] == "screen_run_button"
  assert line["tenant_context"] == {"tenant": "ten_silico", "pod": "pod_us_fintech"}
  assert line["properties"] == {
    "candidate": "cand_01jd8x4r2k",
    "outcome": "scored",
    "latency_ms": 412,
    "token_cost_usd": 0.0047,
    "cache_hit": False,
  }
  assert line["schema_version"] == 1
  assert {"event_id", "occurred_at"} <= line.keys()


def test_a_tenant_reads_only_its_own_recent_events_newest_first() -> None:
  sink = MemorySink(capacity=3)
  bank = TenantContext(tenant=Ref("ten_carbon_bank"))
  for latency in (1, 2, 3, 4):
    sink.emit(scored(latency_ms=latency))
  sink.emit(scored(tenant=bank))

  latencies = [event.properties["latency_ms"] for event in sink.recent(Ref("ten_silico"))]

  assert latencies == [4, 3]
  assert [e.tenant_context for e in sink.recent(Ref("ten_carbon_bank"))] == [bank]
