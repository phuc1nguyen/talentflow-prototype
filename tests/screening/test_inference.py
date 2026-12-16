"""Every Inference adapter's result is held to the same page-evidence and range rules."""

from unicodedata import normalize

import pytest

from talentflow.core.screening.inference import (
  Criterion,
  Evaluation,
  EvaluationPolicy,
  Evidence,
  InferenceResult,
  Scored,
  Unavailable,
  UnavailableReason,
  Unusable,
  UnusableReason,
  band,
  verify,
)
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import TriageReason
from talentflow.core.screening.worker import screen

SQL = "SQL joins for case reconciliation"
QUEUE = "Hàng đợi bất đồng bộ / async job queue"
POLICY = EvaluationPolicy(
  "synthetic-policy-v1",
  (Criterion("sql", 60, SQL), Criterion("queue", 30, QUEUE), Criterion("audit", 10, "Audit")),
)
PAGES = ("Synthetic overview", f"Experience\n{SQL}", f"Skills: {QUEUE}")


def scored(*matched: Evidence, score: float = 0.9) -> Scored:
  return Scored(score, matched, "synthetic-model")


@pytest.mark.parametrize(
  ("score", "expected"),
  [
    (1.0, Band.strong),
    (0.80, Band.strong),
    (0.7999, Band.partial),
    (0.55, Band.partial),
    (0.5499, Band.low),
    (0.30, Band.low),
    (0.2999, Band.insufficient),
    (0.0, Band.insufficient),
  ],
)
def test_band_cutoffs(score: float, expected: Band) -> None:
  assert band(score) is expected


def test_verified_evidence_becomes_the_evaluation_in_policy_order() -> None:
  result = verify(scored(Evidence("queue", 3, QUEUE), Evidence("sql", 2, SQL)), PAGES, POLICY)

  assert result == Evaluation(
    "synthetic-policy-v1",
    0.9,
    Band.strong,
    (Evidence("sql", 2, SQL), Evidence("queue", 3, QUEUE)),
    ("audit",),
    "synthetic-model",
    PAGES,
  )


def test_quotes_match_after_nfc_and_whitespace_collapsing() -> None:
  pages = ("", normalize("NFD", "Skills:\n  Hàng đợi bất   đồng bộ\n/ async job queue"))

  result = verify(scored(Evidence("queue", 2, QUEUE)), pages, POLICY)

  assert isinstance(result, Evaluation)
  assert result.missing == ("sql", "audit")


@pytest.mark.parametrize(
  ("evidence", "reason"),
  [
    pytest.param(Evidence("sql", 3, SQL), UnusableReason.evidence_not_on_page, id="other-page"),
    pytest.param(
      Evidence("sql", 2, "SQL joins for payroll"),
      UnusableReason.evidence_not_on_page,
      id="absent",
    ),
    pytest.param(Evidence("sql", 4, SQL), UnusableReason.evidence_not_on_page, id="no-such-page"),
    pytest.param(Evidence("sql", 0, SQL), UnusableReason.evidence_not_on_page, id="page-zero"),
    pytest.param(Evidence("sql", 2, " \n"), UnusableReason.evidence_not_on_page, id="blank"),
    pytest.param(Evidence("python", 2, SQL), UnusableReason.unknown_criterion, id="unknown"),
  ],
)
def test_any_unverifiable_evidence_makes_the_whole_result_unusable(
  evidence: Evidence, reason: UnusableReason
) -> None:
  result = verify(scored(Evidence("queue", 3, QUEUE), evidence), PAGES, POLICY)

  assert result == Unusable(reason)


@pytest.mark.parametrize("score", [1.2, -0.01, float("nan"), float("inf")])
def test_a_score_outside_zero_to_one_is_unusable(score: float) -> None:
  assert verify(scored(score=score), PAGES, POLICY) == Unusable(UnusableReason.score_out_of_range)


class FakeInference:
  def __init__(self, result: InferenceResult) -> None:
    self.result = result
    self.calls: list[tuple[str, ...]] = []

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> InferenceResult:
    assert policy == POLICY
    self.calls.append(pages)
    return self.result


@pytest.mark.parametrize(
  ("result", "outcome"),
  [
    (Unusable(UnusableReason.malformed), TriageReason.model_output_malformed),
    (Unusable(UnusableReason.score_out_of_range), TriageReason.model_score_out_of_range),
    (Unusable(UnusableReason.evidence_not_on_page), TriageReason.model_evidence_not_on_page),
    (Unusable(UnusableReason.unknown_criterion), TriageReason.model_unknown_criterion),
    (scored(Evidence("sql", 1, SQL)), TriageReason.model_evidence_not_on_page),
    (scored(score=1.2), TriageReason.model_score_out_of_range),
    (Unavailable(UnavailableReason.error), TriageReason.model_unavailable),
    (Unavailable(UnavailableReason.timeout), TriageReason.model_unavailable),
  ],
)
def test_screening_routes_every_failure_to_manual_triage(
  result: InferenceResult, outcome: TriageReason
) -> None:
  assert screen(FakeInference(result), PAGES, POLICY) is outcome


def test_screening_completes_a_verified_insufficient_fit_result_for_human_review() -> None:
  inference = FakeInference(scored(Evidence("audit", 1, "Audit"), score=0.1))

  outcome = screen(inference, ("Audit log owner", *PAGES[1:]), POLICY)

  assert isinstance(outcome, Evaluation)
  assert (outcome.band, outcome.missing) == (Band.insufficient, ("sql", "queue"))


@pytest.mark.parametrize("pages", [(), ("", " \n"), ("\x00",), ("\ud800",)])
def test_invalid_model_input_never_reaches_the_model(pages: tuple[str, ...]) -> None:
  inference = FakeInference(scored())

  assert screen(inference, pages, POLICY) is TriageReason.invalid_model_input
  assert inference.calls == []
