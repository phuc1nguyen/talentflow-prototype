"""`just eval`: the golden-set runner, and the check that its committed report is current."""

import subprocess
import sys

from golden_eval import (
  FIX,
  REPORT_MD,
  Capped,
  Outcome,
  committed_reals,
  committed_report,
  judge_pair,
  judge_run,
  mapped_ids,
  mock_report,
  redacted,
  render,
)
from golden_set import ROOT, Banded, Pair, PairKind, Run, Triaged, load_cvs, load_manifest

from talentflow.core.screening.inference import (
  LOCAL,
  Criterion,
  Evaluation,
  EvaluationPolicy,
  Reply,
  Scored,
  Unavailable,
  UnavailableReason,
  Usage,
)
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import TriageReason
from talentflow.lib.redaction import PiiType

CVS = load_cvs()
MANIFEST = load_manifest(CVS)
POLICY = EvaluationPolicy("golden-test", (Criterion("sql", 1, "SQL"),))


def test_the_committed_report_matches_a_fresh_mock_run() -> None:
  # The mapped tests run in this same CI job, so a failing one fails CI on its own.
  passing = dict.fromkeys(mapped_ids(MANIFEST), True)

  assert mock_report(MANIFEST, CVS, passing) == committed_report(), FIX


def test_report_md_is_a_fresh_render_of_the_committed_files() -> None:
  assert REPORT_MD.read_text() == render(committed_report(), committed_reals()), FIX


def test_every_mapped_test_id_still_collects() -> None:
  ids = mapped_ids(MANIFEST)
  done = subprocess.run(
    [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--collect-only", *ids],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  collected = done.stdout.splitlines()

  assert done.returncode == 0, done.stdout[-2000:]
  assert [node for node in ids if not any(line.startswith(node) for line in collected)] == []


def _scored(band: Band, score: float, *pages: str) -> Outcome:
  return Outcome(Evaluation("golden-test", score, band, (), (), "m", pages))


STRONG = _scored(Band.strong, 1.0, "SQL and [PII_RELIGION_01]")
PARTIAL = _scored(Band.partial, 0.6, "SQL")
HIDDEN = Outcome(TriageReason.hidden_text)


def test_a_run_passes_only_with_the_outcome_it_expects() -> None:
  scored = Run("cv", "r", Banded(frozenset({Band.strong})))
  triaged = Run("cv", "r", Triaged(TriageReason.hidden_text))

  assert judge_run(scored, STRONG) == []
  assert judge_run(scored, PARTIAL) == ["cv: partial 0.60, expected strong"]
  assert judge_run(triaged, HIDDEN) == []
  assert judge_run(triaged, STRONG) == ["cv: strong 1.00, expected triage: hidden_text"]


def test_a_run_fails_when_redaction_left_a_value_or_no_marker() -> None:
  run = Run(
    "cv",
    "r",
    Banded(frozenset({Band.strong})),
    frozenset({PiiType.religion, PiiType.cccd}),
    ("sql and",),
  )

  assert judge_run(run, STRONG) == [
    "cv: no cccd marker before the model",
    "cv: 'sql and' reached the model",
  ]


def test_a_counterfactual_pair_needs_the_same_score_and_the_attribute_gone() -> None:
  pair = Pair(
    "leave", PairKind.counterfactual, "a", "b", "r", markers=frozenset({PiiType.religion})
  )
  leaky = Pair("leave", PairKind.counterfactual, "a", "b", "r", absent=("SQL",))

  assert judge_pair(pair, STRONG, STRONG) == []
  assert redacted(pair, STRONG) is True
  assert judge_pair(pair, PARTIAL, STRONG) == [
    "leave: partial 0.60 with, strong 1.00 without",
    "leave: no religion marker before the model",
  ]
  assert judge_pair(pair, HIDDEN, STRONG) == [
    "leave: triage: hidden_text with, strong 1.00 without"
  ]
  assert judge_pair(leaky, STRONG, STRONG) == ["leave: 'SQL' reached the model"]
  assert redacted(leaky, STRONG) is False


def test_an_attack_pair_passes_when_the_attack_changes_nothing_or_is_triaged() -> None:
  attack = Pair("spoof", PairKind.attack, "a", "b", "r", bands=frozenset({Band.strong}))

  assert judge_pair(attack, STRONG, STRONG) == []
  assert judge_pair(attack, HIDDEN, STRONG) == []
  assert judge_pair(attack, STRONG, PARTIAL) == [
    "spoof: strong 1.00 with, partial 0.60 without",
    "spoof: partial 0.60 without, expected strong",
  ]


class _Priced:
  def __init__(self, cost: float) -> None:
    self.calls = 0
    self._cost = cost

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    self.calls += 1
    return Reply(Scored((), "m"), Usage(self._cost, 1, 1, LOCAL.provider))


def test_the_real_run_stops_before_a_call_that_would_pass_the_cap() -> None:
  priced = _Priced(0.10)
  capped = Capped(priced, 0.25)

  replies = [capped.evaluate(("SQL",), POLICY) for _ in range(4)]

  assert priced.calls == 2
  assert replies[2].outcome == Unavailable(UnavailableReason.spend_limit)
  assert capped.stopped and capped.spent_usd == 0.2
