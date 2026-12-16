"""Screen a synthetic JSON document on stdin with the deterministic Inference mock."""

import json
import sys
from dataclasses import asdict
from typing import cast

from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.core.screening.inference import Criterion, EvaluationPolicy, InvalidEvaluationInput
from talentflow.core.screening.queue import TriageReason
from talentflow.core.screening.worker import screen


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
  fields = dict(pairs)
  if len(fields) != len(pairs):
    raise InvalidEvaluationInput("Object field names must be distinct.")
  return fields


def _fields(value: object, expected: set[str]) -> dict[str, object]:
  if not isinstance(value, dict):
    raise InvalidEvaluationInput("Expected a JSON object.")
  fields = cast("dict[str, object]", value)
  if fields.keys() != expected:
    raise InvalidEvaluationInput("Missing or unexpected object fields.")
  return fields


def _array(value: object) -> list[object]:
  if not isinstance(value, list):
    raise InvalidEvaluationInput("Expected a JSON array.")
  return cast("list[object]", value)


def _string(value: object) -> str:
  if not isinstance(value, str):
    raise InvalidEvaluationInput("Expected a JSON string.")
  return value


def _criterion(value: object) -> Criterion:
  criterion = _fields(value, {"key", "points", "span"})
  points = criterion["points"]
  if type(points) is not int:
    raise InvalidEvaluationInput("Criterion points must be an integer.")
  return Criterion(_string(criterion["key"]), points, _string(criterion["span"]))


def main() -> int:
  try:
    request = _fields(json.load(sys.stdin.buffer, object_pairs_hook=_object), {"pages", "policy"})
    pages = tuple(_string(page) for page in _array(request["pages"]))
    policy_fields = _fields(request["policy"], {"ref", "criteria"})
    policy = EvaluationPolicy(
      _string(policy_fields["ref"]),
      tuple(_criterion(criterion) for criterion in _array(policy_fields["criteria"])),
    )
  except ValueError, RecursionError:
    print(
      json.dumps(
        {
          "error": "invalid_evaluation_input",
          "action": "Supply model-safe pages and a valid policy or route the CV to manual triage.",
        }
      ),
      file=sys.stderr,
    )
    return 2

  outcome = screen(DeterministicInference(), pages, policy)
  if isinstance(outcome, TriageReason):
    print(
      json.dumps({"error": outcome.value, "action": "Route the CV to manual triage."}),
      file=sys.stderr,
    )
    return 2
  result = asdict(outcome)
  del result["pages"]  # the caller sent them
  del result["labels"]  # this contract's criteria carry no labels
  print(json.dumps(result, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  sys.exit(main())
