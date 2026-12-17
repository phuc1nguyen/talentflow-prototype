"""Read back the JSON lines every process appends to `TELEMETRY_PATH`, for the live console.

The web app and the worker are separate processes, so the file is the one place both sets of
events meet. Only the file's tail is read, and a line that does not parse is skipped.
"""

import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from talentflow.core.telemetry.model import REFERENCE, RefKind
from talentflow.core.tenancy import AdminScope, RecruiterScope

TAIL_BYTES = 2 * 1024 * 1024
MODEL_EVENTS = frozenset(
  {
    "screening.evaluation_scored",
    "screening.evaluation_unusable",
    "screening.inference_unavailable",
  }
)

type Scalar = bool | int | float | str | None
SCALARS = (bool, int, float, str, type(None))


@dataclass(frozen=True)
class ConsoleRow:
  event_name: str
  ui_trigger: str | None
  pod: str | None
  occurred_at: datetime
  refs: dict[str, str]
  """Properties whose value is an opaque id, such as `job`."""
  measures: dict[str, Scalar]


def _is_ref(value: Scalar) -> bool:
  if not isinstance(value, str) or (match := REFERENCE.fullmatch(value)) is None:
    return False
  return match["prefix"] in set(RefKind)


def _row(line: str) -> tuple[str, ConsoleRow] | None:
  """The line's Tenant and row, or None for a line that is not an event."""
  try:
    raw = json.loads(line)
    context, properties = raw["tenant_context"], raw["properties"]
    tenant, pod, trigger = context["tenant"], context["pod"], raw["ui_trigger"]
    occurred_at = datetime.fromisoformat(raw["occurred_at"])
    texts = (tenant, raw["event_name"], *properties)
    if not all(isinstance(text, str) for text in texts) or occurred_at.tzinfo is None:
      return None
    if not all(value is None or isinstance(value, str) for value in (pod, trigger)):
      return None
    if not all(isinstance(value, SCALARS) for value in properties.values()):
      return None
    row = ConsoleRow(
      event_name=raw["event_name"],
      ui_trigger=trigger,
      pod=pod,
      occurred_at=occurred_at,
      refs={name: value for name, value in properties.items() if _is_ref(value)},
      measures={name: value for name, value in properties.items() if not _is_ref(value)},
    )
    return tenant, row
  except ValueError, KeyError, TypeError, AttributeError:
    return None


def _tail(path: Path) -> list[str]:
  try:
    with path.open("rb") as stream:
      size = stream.seek(0, 2)
      stream.seek(max(0, size - TAIL_BYTES))
      lines = stream.read().decode("utf-8", errors="replace").splitlines()
  except OSError:
    return []
  return lines[1:] if size > TAIL_BYTES else lines


def _cleared(row: ConsoleRow, clearance: int) -> bool:
  """Fails closed: an event without a tier, such as a refused approval, is hidden."""
  tier = row.measures.get("confidentiality_tier")
  return isinstance(tier, int) and not isinstance(tier, bool) and tier <= clearance


def _visible(row: ConsoleRow, scope: RecruiterScope | AdminScope) -> bool:
  """A Recruiter sees events outside any Client Pod or in one of theirs, about a subject at or
  below their Clearance, as row-level security allows. An Admin sees every event of the Tenant:
  events carry no personal data."""
  match scope:
    case RecruiterScope(pods=pods, clearance=clearance):
      in_pods = row.pod is None or row.pod in {pod.value for pod in pods}
      return in_pods and _cleared(row, int(clearance))
    case AdminScope():
      return True


def scoped_events(path: Path, scope: RecruiterScope | AdminScope) -> list[ConsoleRow]:
  """The scope's Tenant's events that `scope` may see, newest first."""
  rows = [
    row
    for tenant, row in filter(None, map(_row, _tail(path)))
    if tenant == scope.tenant.value and _visible(row, scope)
  ]
  return sorted(rows, key=lambda row: row.occurred_at, reverse=True)


def _percentile(values: Sequence[float], share: float) -> float | None:
  """Nearest rank: the smallest value at or above `share` of the values."""
  if not values:
    return None
  ordered = sorted(values)
  return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _numbers(rows: Iterable[ConsoleRow], name: str) -> list[float]:
  return [
    float(value)
    for row in rows
    if isinstance(value := row.measures.get(name), int | float) and not isinstance(value, bool)
  ]


def _first(rows: Iterable[ConsoleRow], event_name: str) -> dict[str, datetime]:
  """When each job first reached `event_name`."""
  found: dict[str, datetime] = {}
  for row in sorted(rows, key=lambda row: row.occurred_at):
    if row.event_name == event_name and (job := row.refs.get("job")) is not None:
      found.setdefault(job, row.occurred_at)
  return found


@dataclass(frozen=True)
class Figure:
  label: str
  value: str
  formula: str


def _seconds(value: float | None) -> str:
  return "No data" if value is None else f"{value:.1f} s"


def _p50_p95(values: Sequence[float], unit: str, digits: int) -> str:
  p50, p95 = _percentile(values, 0.5), _percentile(values, 0.95)
  if p50 is None or p95 is None:
    return "No data"
  return f"{p50:.{digits}f} {unit} / {p95:.{digits}f} {unit}"


def figures(rows: Sequence[ConsoleRow]) -> tuple[Figure, ...]:
  """The 04 CV Screening impact numbers, by #19's formulas, over these events."""
  queued = _first(rows, "screening.job_queued")
  scored = _first(rows, "screening.evaluation_scored")
  saved = _first(rows, "screening.disposition_saved")
  screen = [(scored[job] - at).total_seconds() for job, at in queued.items() if job in scored]
  review = [(saved[job] - at).total_seconds() for job, at in scored.items() if job in saved]
  model = [row for row in rows if row.event_name in MODEL_EVENTS]
  latency = _numbers(model, "latency_ms")
  triaged = _first(rows, "screening.job_triaged").keys() & queued.keys()
  cost, scored_count = sum(_numbers(model, "token_cost_usd")), len(scored)
  pages, text_pages = sum(_numbers(model, "page_count")), sum(_numbers(model, "text_page_count"))
  return (
    Figure(
      "Time to screen a CV, p50 / p95",
      _p50_p95(screen, "s", 1),
      "evaluation_scored - job_queued, per job",
    ),
    Figure(
      "Model latency, p50 / p95",
      _p50_p95(latency, "ms", 0),
      "latency_ms on scored, unusable and unavailable",
    ),
    Figure(
      "Reviewer step time, p50",
      _seconds(_percentile(review, 0.5)),
      "disposition_saved - evaluation_scored, per job",
    ),
    Figure(
      "Manual triage rate",
      f"{len(triaged) / len(queued):.0%}" if queued else "No data",
      "jobs triaged ÷ jobs queued, overall",
    ),
    Figure(
      "AI cost per Evaluation",
      f"${cost / scored_count:.4f}" if scored_count else "No data",
      "Σ token_cost_usd ÷ evaluation_scored; target $0.08",
    ),
    Figure(
      "Share of pages parsed, readable CVs",
      f"{text_pages / pages:.0%}" if pages else "No data",
      "Σ text_page_count ÷ Σ page_count",
    ),
  )


def scorecard_figures(rows: Sequence[ConsoleRow]) -> tuple[Figure, ...]:
  """The 07 Blind Scorecards impact numbers, by #19's formulas, over these events."""
  revealed = [row for row in rows if row.event_name == "scorecards.panel_revealed"]
  submitted = sum(_numbers(revealed, "submitted_count"))
  assigned = submitted + sum(_numbers(revealed, "did_not_submit_count"))
  return (
    Figure(
      "Feedback wait per Candidate, p50 / p95",
      _p50_p95(_numbers(revealed, "duration_sec"), "s", 0),
      "panel_revealed - panel_created, per Panel",
    ),
    Figure(
      "Scorecards submitted before the Reveal",
      f"{submitted / assigned:.0%}" if assigned else "No data",
      "Σ submitted_count ÷ Σ (submitted_count + did_not_submit_count)",
    ),
  )
