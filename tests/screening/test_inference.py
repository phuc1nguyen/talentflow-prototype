"""Every Inference adapter's Evidence is held to the same page rules and scored by one rule."""

from unicodedata import normalize

import pytest

from talentflow.core.screening.inference import (
  LOCAL,
  Criterion,
  Evaluation,
  EvaluationPolicy,
  Evidence,
  InferenceResult,
  Reply,
  Scored,
  Unavailable,
  UnavailableReason,
  Unusable,
  UnusableReason,
  band,
  score,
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


def scored(*matched: Evidence) -> Scored:
  return Scored(matched, "synthetic-model")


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


def test_citing_nothing_while_a_criterion_span_is_on_a_page_is_unusable() -> None:
  assert verify(scored(), PAGES, POLICY) == Unusable(UnusableReason.no_evidence)


def test_citing_nothing_when_only_a_zero_point_span_is_on_a_page_scores_insufficient() -> None:
  policy = EvaluationPolicy(
    "synthetic-policy-v1", (Criterion("sql", 10, SQL), Criterion("bonus", 0, "Audit"))
  )

  result = verify(scored(), ("Audit trail owner",), policy)

  assert isinstance(result, Evaluation)
  assert (result.score, result.band) == (0.0, Band.insufficient)


def test_citing_nothing_on_a_cv_without_any_criterion_span_scores_insufficient() -> None:
  pages = ("Synthetic overview", "Experience\nRetail floor supervisor")

  result = verify(scored(), pages, POLICY)

  assert isinstance(result, Evaluation)
  assert (result.score, result.band, result.missing) == (
    0.0,
    Band.insufficient,
    ("sql", "queue", "audit"),
  )


@pytest.mark.parametrize(
  ("matched", "expected"),
  [
    pytest.param((), 0.0, id="nothing-cited"),
    pytest.param((Evidence("audit", 1, "Audit"),), 0.1, id="one-criterion"),
    pytest.param(
      (Evidence("sql", 2, SQL), Evidence("queue", 3, QUEUE), Evidence("audit", 1, "Audit")),
      1.0,
      id="every-criterion",
    ),
    pytest.param(
      (Evidence("sql", 2, SQL), Evidence("sql", 2, "SQL joins")), 0.6, id="cited-twice-counts-once"
    ),
  ],
)
def test_the_score_is_cited_criterion_points_over_total_points(
  matched: tuple[Evidence, ...], expected: float
) -> None:
  assert score(matched, POLICY) == expected


def test_the_evaluation_score_comes_from_its_evidence_not_from_the_model() -> None:
  result = verify(scored(Evidence("sql", 2, SQL)), PAGES, POLICY)

  assert isinstance(result, Evaluation)
  assert (result.score, result.band) == (0.6, Band.partial)


class FakeInference:
  def __init__(self, result: InferenceResult) -> None:
    self.result = result
    self.calls: list[tuple[str, ...]] = []

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    assert policy == POLICY
    self.calls.append(pages)
    return Reply(self.result, LOCAL)


@pytest.mark.parametrize(
  ("result", "outcome"),
  [
    (Unusable(UnusableReason.malformed), TriageReason.model_output_malformed),
    (Unusable(UnusableReason.evidence_not_on_page), TriageReason.model_evidence_not_on_page),
    (Unusable(UnusableReason.unknown_criterion), TriageReason.model_unknown_criterion),
    (scored(Evidence("sql", 1, SQL)), TriageReason.model_evidence_not_on_page),
    (Unavailable(UnavailableReason.error), TriageReason.model_unavailable),
    (Unavailable(UnavailableReason.timeout), TriageReason.model_unavailable),
  ],
)
def test_screening_routes_every_failure_to_manual_triage(
  result: InferenceResult, outcome: TriageReason
) -> None:
  assert screen(FakeInference(result), PAGES, POLICY) is outcome


def test_screening_completes_a_verified_insufficient_fit_result_for_human_review() -> None:
  inference = FakeInference(scored(Evidence("audit", 1, "Audit")))

  outcome = screen(inference, ("Audit log owner", *PAGES[1:]), POLICY)

  assert isinstance(outcome, Evaluation)
  assert (outcome.band, outcome.missing) == (Band.insufficient, ("sql", "queue"))


@pytest.mark.parametrize("pages", [(), ("", " \n"), ("\x00",), ("\ud800",)])
def test_invalid_model_input_never_reaches_the_model(pages: tuple[str, ...]) -> None:
  inference = FakeInference(scored())

  assert screen(inference, pages, POLICY) is TriageReason.invalid_model_input
  assert inference.calls == []
