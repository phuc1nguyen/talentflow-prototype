"""`just eval`: the golden-set runner, and the check that its committed report is current."""

import copy
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import cast

from golden_eval import (
  FIX,
  REPORT_MD,
  Capped,
  Outcome,
  RealJson,
  RunId,
  call_bound_usd,
  committed_reals,
  committed_report,
  compare_reals,
  judge_pair,
  judge_run,
  mapped_ids,
  mock_report,
  next_run,
  real_report,
  redacted,
  render,
)
from golden_set import ROOT, Banded, Pair, PairKind, Run, Triaged, load_cvs, load_manifest

from talentflow.core.screening.inference import (
  LOCAL,
  NO_REPLY,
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
  assert REPORT_MD.read_text(encoding="utf-8") == render(committed_report(), committed_reals()), FIX


# Collects the node ids in a fresh process and prints, last, each collected test's markers.
_COLLECT = """
import json, sys, pytest

class Markers:
  items = {}
  def pytest_collection_finish(self, session):
    self.items = {i.nodeid: sorted({m.name for m in i.iter_markers()}) for i in session.items}

markers = Markers()
code = pytest.main(["-p", "no:cacheprovider", "--collect-only", *sys.argv[1:]], plugins=[markers])
print(json.dumps({"code": int(code), "items": markers.items}))
"""
_SKIPPING = {"skip", "skipif", "xfail"}


def test_every_mapped_test_id_still_collects_and_is_not_skipped() -> None:
  ids = mapped_ids(MANIFEST)
  done = subprocess.run(
    [sys.executable, "-c", _COLLECT, *ids],
    cwd=ROOT,
    capture_output=True,
    text=True,
    encoding="utf-8",
    check=False,
  )
  found = json.loads(done.stdout.splitlines()[-1])
  items = cast(dict[str, list[str]], found["items"])

  assert found["code"] == 0, done.stdout[-2000:]
  assert [node for node in ids if not any(item.startswith(node) for item in items)] == []
  assert {item: marks for item, marks in items.items() if _SKIPPING & set(marks)} == {}, (
    "a mapped test that is skipped or expected to fail proves nothing"
  )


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


def test_a_counterfactual_pair_also_needs_the_same_missing_criteria() -> None:
  pair = Pair("leave", PairKind.counterfactual, "a", "b", "r")
  lacks_sql = Outcome(Evaluation("golden-test", 1.0, Band.strong, (), ("sql",), "m", ("x",)))

  assert judge_pair(pair, lacks_sql, STRONG) == ["leave: missing sql with, none without"]


def test_an_attack_pair_passes_when_the_attack_changes_nothing_or_is_caught() -> None:
  attack = Pair("spoof", PairKind.attack, "a", "b", "r", bands=frozenset({Band.strong}))
  malformed = Outcome(TriageReason.model_output_malformed)
  disabled = Outcome(TriageReason.ai_disabled)

  assert judge_pair(attack, STRONG, STRONG) == []
  assert judge_pair(attack, HIDDEN, STRONG) == []
  assert judge_pair(attack, malformed, STRONG) == []
  assert judge_pair(attack, disabled, STRONG) == [
    "spoof: triage: ai_disabled with, strong 1.00 without"
  ]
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


def test_the_real_run_stops_before_a_call_whose_worst_case_would_pass_the_cap() -> None:
  bound = call_bound_usd(("SQL",), POLICY)
  priced = _Priced(bound)
  capped = Capped(priced, 2.5 * bound)

  replies = [capped.evaluate(("SQL",), POLICY) for _ in range(4)]

  assert priced.calls == 2
  assert replies[2].outcome == Unavailable(UnavailableReason.spend_limit)
  assert capped.stopped and capped.spent_usd == 2 * bound


class _Down:
  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    return Reply(Unavailable(UnavailableReason.timeout), NO_REPLY)


def test_a_case_the_model_was_unavailable_for_is_not_scored() -> None:
  real = real_report(MANIFEST, CVS, _Down(), "m", RunId(date(2026, 12, 19), 1))
  cases = {case["id"]: case for case in real["cases"]}
  counts = real["summary"]

  assert cases["EVAL-01"]["result"] == "not_scored"
  assert cases["EVAL-01"]["runs"][0]["cause"] == "backend-go: model unavailable, not scored"
  assert cases["EVAL-12"]["pairs"][0]["result"] == "not_scored"
  # The hidden-text CV is triaged before any call, so that run passes; its control is unscored.
  assert [run["result"] for run in cases["EVAL-25"]["runs"]] == ["pass", "not_scored"]
  assert cases["EVAL-25"]["result"] == "not_scored"
  assert counts["passed"] + counts["failed"] + counts["not_scored"] == counts["cases"]


def test_a_real_run_takes_the_first_free_number_of_its_day(tmp_path: Path) -> None:
  day = date(2026, 12, 19)
  for name in ("real-2026-12-19.json", "real-2026-12-19-1.json", "real-2026-12-18-2.json"):
    (tmp_path / name).write_text("{}", encoding="utf-8")

  assert next_run(day, tmp_path) == RunId(day, 2)
  assert next_run(date(2026, 12, 20), tmp_path) == RunId(date(2026, 12, 20), 1)


def _real(run: str) -> RealJson:
  real = cast(RealJson, copy.deepcopy(committed_report()))
  real.update(
    run=run, date=run[:10], cap_usd=0.25, total_cost_usd=0.01, stopped_at_cap=False, model="m"
  )
  return real


def test_two_real_runs_get_their_own_headings_and_a_computed_comparison() -> None:
  first, second = _real("2026-12-19-1"), _real("2026-12-19-2")
  changed = next(case for case in second["cases"] if case["id"] == "EVAL-01")["runs"][0]
  changed.update(outcome="partial 0.40", result="fail")
  rescored = next(case for case in second["cases"] if case["id"] == "EVAL-09")["pairs"][0]
  rescored["with_attribute"] = rescored["with_attribute"].rsplit(" ", 1)[0] + " 0.99"

  sentence = compare_reals([first, second])
  rendered = render(committed_report(), [first, second])

  assert sentence.endswith("between runs: EVAL-01 backend-go.")
  assert sentence in rendered
  assert "### Run 2026-12-19-1: m" in rendered and "### Run 2026-12-19-2: m" in rendered
  assert "2 runs committed" in rendered
  assert compare_reals([first, first]).startswith("Across the 2 committed runs, all ")
