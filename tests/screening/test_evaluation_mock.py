"""The deterministic Inference mock and its command-line contract."""

import json
import subprocess
import sys
from dataclasses import replace
from unicodedata import normalize

import pytest

from talentflow.adapters.inference.screening.mock import MODEL, DeterministicInference
from talentflow.core.screening.inference import (
  Criterion,
  Evaluation,
  EvaluationPolicy,
  Evidence,
  InvalidEvaluationInput,
)
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import JobOutcome
from talentflow.core.screening.worker import screen

MODULE = "talentflow.adapters.cli.screening.evaluation_mock"
QUEUE_SPAN = "Hàng đợi bất đồng bộ / async job queue"
SQL_SPAN = "SQL joins for case reconciliation"
POLICY = EvaluationPolicy(
  ref="bp02-criteria-v1",
  criteria=(
    Criterion("sql", 25, SQL_SPAN),
    Criterion("queue", 35, QUEUE_SPAN),
    Criterion("audit", 25, "Đối soát nhật ký / audit trail reconciliation"),
    Criterion("continuity", 15, "Disaster-recovery rehearsal"),
  ),
)


def evaluate(pages: tuple[str, ...], policy: EvaluationPolicy) -> JobOutcome:
  return screen(DeterministicInference(), pages, policy)


def test_literal_matches_the_first_occurrence_in_normalized_page_order() -> None:
  pages = (
    SQL_SPAN,
    "",
    normalize("NFD", f"🔎 {QUEUE_SPAN}\n{QUEUE_SPAN}"),
    QUEUE_SPAN,
  )
  expected = Evaluation(
    policy_version="bp02-criteria-v1",
    score=0.60,
    band=Band.partial,
    matched=(Evidence("sql", 1, SQL_SPAN), Evidence("queue", 3, QUEUE_SPAN)),
    missing=("audit", "continuity"),
    model=MODEL,
    pages=pages,
  )
  normalized = tuple(normalize("NFC", page) for page in pages)
  later = evaluate((pages[0], "", "", pages[3]), POLICY)
  insufficient = evaluate((SQL_SPAN, "synthetic other experience"), POLICY)

  assert evaluate(pages, POLICY) == expected
  assert evaluate(normalized, POLICY) == replace(expected, pages=normalized)
  assert isinstance(later, Evaluation) and later.matched[1].page == 4
  assert isinstance(insufficient, Evaluation) and insufficient.band is Band.insufficient


@pytest.mark.parametrize(
  ("matched_points", "band"),
  [
    (80, Band.strong),
    (79, Band.partial),
    (55, Band.partial),
    (54, Band.low),
    (30, Band.low),
    (29, Band.insufficient),
  ],
)
def test_band_cutoffs(matched_points: int, band: Band) -> None:
  policy = EvaluationPolicy(
    "cutoffs-v1",
    (
      Criterion("matched", matched_points, "found"),
      Criterion("missing", 100 - matched_points, "absent"),
    ),
  )

  result = evaluate(("found",), policy)

  assert isinstance(result, Evaluation) and result.band is band


def test_invalid_policy_is_rejected_before_it_can_produce_an_evaluation() -> None:
  with pytest.raises(InvalidEvaluationInput):
    Criterion("bad", -1, "span")
  with pytest.raises(InvalidEvaluationInput):
    EvaluationPolicy("zero", (Criterion("zero", 0, "span"),))
  with pytest.raises(InvalidEvaluationInput):
    EvaluationPolicy("duplicates", (Criterion("same", 1, "a"), Criterion("same", 1, "b")))


def test_cli_returns_the_documented_json_result() -> None:
  request = {
    "pages": ["Safe CV", "SQL"],
    "policy": {
      "ref": "mock-v1",
      "criteria": [{"key": "sql", "points": 1, "span": "SQL"}],
    },
  }
  process = subprocess.run(
    [sys.executable, "-m", MODULE],
    input=json.dumps(request),
    text=True,
    capture_output=True,
    check=True,
  )

  assert not process.stderr
  assert json.loads(process.stdout) == {
    "policy_version": "mock-v1",
    "score": 1.0,
    "band": "strong",
    "matched": [{"criterion": "sql", "page": 2, "quote": "SQL"}],
    "missing": [],
    "model": MODEL,
  }


@pytest.mark.parametrize(
  "request_json",
  [
    "[sensitive-invalid-json",
    '{"pages":[3],"policy":{"ref":"test","criteria":[{"key":"a","points":3,"span":"A"}]}}',
    '{"pages":["A"],"policy":{"ref":"test","criteria":[{"key":"a","points":true,"span":"A"}]}}',
    '{"pages":["A"],"policy":{"ref":"test","criteria":[{"key":"a","points":3,"span":9}]}}',
    '{"pages":["A"],"policy":{"ref":"test","ref":"other","criteria":[]}}',
  ],
)
def test_cli_fails_closed_for_invalid_model_input(request_json: str) -> None:
  process = subprocess.run(
    [sys.executable, "-m", MODULE],
    input=request_json,
    text=True,
    capture_output=True,
    check=False,
  )

  assert process.returncode == 2
  assert not process.stdout
  assert json.loads(process.stderr)["error"] == "invalid_evaluation_input"
  assert "sensitive-invalid-json" not in process.stderr


def test_cli_routes_blank_pages_to_manual_triage() -> None:
  request = '{"pages":[" "],"policy":{"ref":"test","criteria":[{"key":"a","points":3,"span":"A"}]}}'
  process = subprocess.run(
    [sys.executable, "-m", MODULE], input=request, text=True, capture_output=True, check=False
  )

  assert process.returncode == 2
  assert not process.stdout
  assert json.loads(process.stderr)["error"] == "invalid_model_input"
