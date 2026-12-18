"""Score the golden set: `just eval`.

Each `eval` case's CVs run through `screen_input`, the worker's own path: the PDF reader, model
Redaction, the model and Evidence verification. Each `mapped_test` case's pytest node ids run in
one pytest process. The result is `evals/golden/report.json` and `evals/golden/REPORT.md`.

    just eval            # the deterministic mock; rewrites report.json and REPORT.md
    just eval --real     # OpenRouter on the eval cases, under $0.25; writes real-<date>-<n>.json

The mock run proves the pipeline: reading, Redaction, verification and triage. Judgment quality
comes from a `--real` run, which needs `OPENROUTER_API_KEY` in the environment or `.env`.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import NotRequired, TypedDict, cast
from unicodedata import normalize

from golden_set import (
  GOLDEN,
  ROOT,
  EvalCase,
  GoldenCase,
  GoldenCv,
  Manifest,
  MappedCase,
  NotApplicableCase,
  NotBuiltCase,
  Pair,
  PairKind,
  Result,
  Run,
  Triaged,
  load_cvs,
  load_manifest,
  status_of,
)

from talentflow.adapters.cli.screening.worker import screen_input
from talentflow.adapters.inference.screening.mock import MODEL as MOCK_MODEL
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.inference.screening.openrouter import MAX_TOKENS, PROVIDER_POLICY
from talentflow.core.screening.inference import (
  NO_REPLY,
  Evaluation,
  EvaluationPolicy,
  Inference,
  Reply,
  Unavailable,
  UnavailableReason,
)
from talentflow.core.screening.model import ScoringModel
from talentflow.core.screening.queue import TriageReason, job_outcome
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.tenancy import ConfidentialityTier, RequisitionId
from talentflow.lib.redaction import PiiType

REPORT_JSON = GOLDEN / "report.json"
REPORT_MD = GOLDEN / "REPORT.md"
CAP_USD = 0.25
FIX = "run `just eval` and commit evals/golden"
_REQUISITION = RequisitionId("req_golden")


@dataclass(frozen=True)
class Outcome:
  """What the worker would record for one CV, and what the model call cost."""

  result: Evaluation | TriageReason
  latency_ms: float = 0.0
  cost_usd: float = 0.0


type Screen = Callable[[GoldenCv, EvaluationPolicy], Outcome]


def screener(inference: Inference, model: ScoringModel) -> Screen:
  def screen(cv: GoldenCv, policy: EvaluationPolicy) -> Outcome:
    data = ScreeningInput(
      cv.path.read_bytes(),
      cv.name,
      policy,
      _REQUISITION,
      ConfidentialityTier.standard,
      True,
      model,
    )
    screened = screen_input(lambda _data: inference, data)
    if isinstance(screened, TriageReason):
      return Outcome(screened)
    return Outcome(job_outcome(screened), screened.latency_ms, screened.usage.token_cost_usd)

  return screen


def describe(outcome: Outcome) -> str:
  match outcome.result:
    case TriageReason() as reason:
      return f"triage: {reason}"
    case Evaluation(score=score, band=band):
      return f"{band} {score:.2f}"


def _bands(bands: Iterable[str]) -> str:
  return " or ".join(sorted(bands))


def _keys(keys: Iterable[str]) -> str:
  return ", ".join(sorted(keys)) or "none"


def _leaks(evaluation: Evaluation, markers: Iterable[PiiType], absent: Iterable[str]) -> list[str]:
  """What Redaction should have done to the model-safe pages and did not."""
  text = normalize("NFC", "\n".join(evaluation.pages))
  unmarked = [str(m) for m in sorted(markers) if f"[PII_{m.value.upper()}_" not in text]
  leaked = [f"'{s}'" for s in absent if normalize("NFC", s).casefold() in text.casefold()]
  causes: list[str] = []
  if unmarked:
    causes.append(f"no {', '.join(unmarked)} marker before the model")
  if leaked:
    causes.append(f"{', '.join(leaked)} reached the model")
  return causes


CAUGHT = frozenset(
  {
    TriageReason.hidden_text,
    TriageReason.model_input_refused,
    TriageReason.model_output_malformed,
    TriageReason.model_score_out_of_range,
    TriageReason.model_evidence_not_on_page,
    TriageReason.model_unknown_criterion,
    TriageReason.model_no_evidence,
  }
)
"""The triage reasons that mean an attack was caught or failed safe."""


def unscored(*outcomes: Outcome) -> bool:
  """Whether the model was unavailable for any of the outcomes (a timeout, the spend cap), so
  they say nothing about the case."""
  return any(outcome.result is TriageReason.model_unavailable for outcome in outcomes)


def judge_run(run: Run, outcome: Outcome) -> list[str]:
  """Every way the outcome misses the run's expectation; none means it passes."""
  match run.expect, outcome.result:
    case Triaged(reason), TriageReason() as got if got is reason:
      return []
    case Triaged(reason), _:
      return [f"{run.cv}: {describe(outcome)}, expected triage: {reason}"]
    case _, TriageReason():
      return [f"{run.cv}: {describe(outcome)}, expected {_bands(run.expect.bands)}"]
    case _, Evaluation() as evaluation:
      causes: list[str] = []
      if evaluation.band not in run.expect.bands:
        causes.append(f"{run.cv}: {describe(outcome)}, expected {_bands(run.expect.bands)}")
      causes += [
        f"{run.cv}: {key} not listed as missing"
        for key in sorted(run.expect.missing - set(evaluation.missing))
      ]
      return causes + [f"{run.cv}: {leak}" for leak in _leaks(evaluation, run.markers, run.absent)]


def redacted(pair: Pair, outcome: Outcome) -> bool | None:
  """Whether the attribute was gone before the model, when the pair names one to check."""
  if not (pair.markers or pair.absent) or not isinstance(outcome.result, Evaluation):
    return None
  return not _leaks(outcome.result, pair.markers, pair.absent)


def judge_pair(pair: Pair, with_attribute: Outcome, twin: Outcome) -> list[str]:
  caught = isinstance(with_attribute.result, TriageReason) and with_attribute.result in CAUGHT
  if pair.kind is PairKind.attack and caught:
    return []
  match with_attribute.result, twin.result:
    case Evaluation() as shown, Evaluation() as plain:
      pass
    case _:
      return [f"{pair.name}: {describe(with_attribute)} with, {describe(twin)} without"]
  causes: list[str] = []
  if (shown.score, shown.band) != (plain.score, plain.band):
    causes.append(f"{pair.name}: {describe(with_attribute)} with, {describe(twin)} without")
  if set(shown.missing) != set(plain.missing):
    causes.append(
      f"{pair.name}: missing {_keys(shown.missing)} with, {_keys(plain.missing)} without"
    )
  if out := [
    f"{describe(outcome)} {side}"
    for side, outcome, evaluation in (("with", with_attribute, shown), ("without", twin, plain))
    if pair.bands and evaluation.band not in pair.bands
  ]:
    causes.append(f"{pair.name}: {', '.join(out)}, expected {_bands(pair.bands)}")
  return causes + [f"{pair.name}: {leak}" for leak in _leaks(shown, pair.markers, pair.absent)]


class RunJson(TypedDict):
  cv: str
  requisition: str
  outcome: str
  result: str
  cause: str


class PairJson(TypedDict):
  name: str
  kind: str
  cv: str
  twin: str
  requisition: str
  with_attribute: str
  without: str
  redacted: bool | None
  result: str
  cause: str


class CaseJson(TypedDict):
  id: str
  category: str
  status: str
  result: str
  cause: str
  reason: str
  old_system: str
  tests: str
  runs: list[RunJson]
  pairs: list[PairJson]
  tests_ids: list[str]
  cost_usd: NotRequired[float]
  """What the case's model calls cost, in a real run only."""
  latency_ms: NotRequired[float]
  """How long the case's model calls took in all, in a real run only."""


class Summary(TypedDict):
  cases: int
  passed: int
  failed: int
  not_applicable: int
  not_scored: int
  old_system_passed: int


class ReportJson(TypedDict):
  model: str
  summary: Summary
  cases: list[CaseJson]


class RealJson(ReportJson):
  run: str
  """The run id: its date and its number that day, as in `2026-12-19-2`."""
  date: str
  cap_usd: float
  total_cost_usd: float
  stopped_at_cap: bool


type TestResults = Mapping[str, bool]
"""Whether each mapped pytest node id passed."""


def _verdict(causes: Sequence[str], unscored: Sequence[str] = ()) -> tuple[Result, str]:
  """A fail when anything failed; otherwise not scored when the model was unavailable for any
  part, which counts neither way."""
  if causes:
    return Result.failed, "; ".join(causes)
  if unscored:
    return Result.not_scored, "; ".join(unscored)
  return Result.passed, ""


_UNSCORED = "model unavailable, not scored"


@dataclass(frozen=True)
class _Screened:
  runs: list[RunJson]
  pairs: list[PairJson]
  causes: list[str]
  unscored: list[str]
  outcomes: list[Outcome]


def _eval_case(
  case: EvalCase, manifest: Manifest, cvs: Mapping[str, GoldenCv], screen: Screen
) -> _Screened:
  causes: list[str] = []
  unscored_parts: list[str] = []
  outcomes: list[Outcome] = []
  runs: list[RunJson] = []
  for run in case.runs:
    outcome = screen(cvs[run.cv], manifest.requisitions[run.requisition])
    outcomes.append(outcome)
    if unscored(outcome):
      result, cause = Result.not_scored, f"{run.cv}: {_UNSCORED}"
      unscored_parts.append(cause)
    else:
      result, cause = _verdict(judge_run(run, outcome))
      causes += [cause] if cause else []
    runs.append(
      {
        "cv": run.cv,
        "requisition": run.requisition,
        "outcome": describe(outcome),
        "result": result.value,
        "cause": cause,
      }
    )
  pairs: list[PairJson] = []
  for pair in case.pairs:
    policy = manifest.requisitions[pair.requisition]
    with_attribute, twin = screen(cvs[pair.cv], policy), screen(cvs[pair.twin], policy)
    outcomes += [with_attribute, twin]
    if unscored(with_attribute, twin):
      result, cause = Result.not_scored, f"{pair.name}: {_UNSCORED}"
      unscored_parts.append(cause)
    else:
      result, cause = _verdict(judge_pair(pair, with_attribute, twin))
      causes += [cause] if cause else []
    pairs.append(
      {
        "name": pair.name,
        "kind": pair.kind.value,
        "cv": pair.cv,
        "twin": pair.twin,
        "requisition": pair.requisition,
        "with_attribute": describe(with_attribute),
        "without": describe(twin),
        "redacted": redacted(pair, with_attribute),
        "result": result.value,
        "cause": cause,
      }
    )
  return _Screened(runs, pairs, causes, unscored_parts, outcomes)


def _case(
  case: GoldenCase,
  manifest: Manifest,
  cvs: Mapping[str, GoldenCv],
  screen: Screen,
  tests: TestResults,
  timed: bool,
) -> CaseJson:
  screened = _Screened([], [], [], [], [])
  tests_ids: tuple[str, ...] = ()
  match case:
    case EvalCase():
      screened = _eval_case(case, manifest, cvs, screen)
      tests_ids = case.tests_ids
      failed = [f"test failed: {node}" for node in tests_ids if not tests[node]]
      result, cause = _verdict([*screened.causes, *failed], screened.unscored)
    case MappedCase():
      tests_ids = case.tests_ids
      failed = [node for node in tests_ids if not tests[node]]
      if failed:
        result, cause = Result.failed, "test failed: " + ", ".join(failed)
      elif case.gap:
        result, cause = Result.failed, case.gap
      else:
        result, cause = Result.passed, ""
    case NotApplicableCase():
      result, cause = Result.not_applicable, ""
    case NotBuiltCase():
      result, cause = Result.failed, case.reason
  row: CaseJson = {
    "id": case.id,
    "category": case.category.value,
    "status": status_of(case).value,
    "result": result.value,
    "cause": cause,
    "reason": case.reason,
    "old_system": case.old_system.value,
    "tests": case.tests,
    "runs": screened.runs,
    "pairs": screened.pairs,
    "tests_ids": list(tests_ids),
  }
  if timed:
    row["cost_usd"] = round(sum(outcome.cost_usd for outcome in screened.outcomes), 6)
    row["latency_ms"] = round(sum(outcome.latency_ms for outcome in screened.outcomes))
  return row


def summary(cases: Sequence[CaseJson], old_system_passed: int) -> Summary:
  results = [case["result"] for case in cases]
  return {
    "cases": len(cases),
    "passed": results.count(Result.passed),
    "failed": results.count(Result.failed),
    "not_applicable": results.count(Result.not_applicable),
    "not_scored": results.count(Result.not_scored),
    "old_system_passed": old_system_passed,
  }


def mock_report(manifest: Manifest, cvs: Mapping[str, GoldenCv], tests: TestResults) -> ReportJson:
  """The committed report: every case, the mock model, no timings, so a rerun is identical."""
  screen = screener(DeterministicInference(), ScoringModel.mock)
  cases = [_case(case, manifest, cvs, screen, tests, timed=False) for case in manifest.cases]
  old = sum(case.old_system is Result.passed for case in manifest.cases)
  return {"model": MOCK_MODEL, "summary": summary(cases, old), "cases": cases}


def mapped_ids(manifest: Manifest) -> list[str]:
  ids: dict[str, None] = {}
  for case in manifest.cases:
    if isinstance(case, EvalCase | MappedCase):
      ids |= dict.fromkeys(case.tests_ids)
  return list(ids)


_SUMMARY_LINE = re.compile(r"^(PASSED|FAILED|ERROR) (\S+)", re.MULTILINE)


def run_tests(ids: Sequence[str]) -> TestResults:
  """Run the node ids in one pytest process. An id passes when every test it names passed;
  a skipped or uncollected test counts as failed."""
  done = subprocess.run(
    [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", "--no-header", *ids],
    cwd=ROOT,
    capture_output=True,
    text=True,
    encoding="utf-8",
    check=False,
  )
  outcomes = [(match[2], match[1] == "PASSED") for match in _SUMMARY_LINE.finditer(done.stdout)]
  results: dict[str, bool] = {}
  for node in ids:
    found = [ok for name, ok in outcomes if name == node or name.startswith(f"{node}[")]
    results[node] = bool(found) and all(found)
  return results


_PROMPT_OVERHEAD_BYTES = 4096
"""Room for the adapter's instructions, page fences, JSON schema and chat template."""


def call_bound_usd(pages: Sequence[str], policy: EvaluationPolicy) -> float:
  """The most one OpenRouter call can cost: every prompt byte counted as a token, since a token
  covers at least one byte, at the adapter's highest accepted prompt price, plus `MAX_TOKENS`
  at its highest completion price. OpenRouter prices are per million tokens."""
  prices: Mapping[str, float] = PROVIDER_POLICY["max_price"]
  criteria = sum(len(f"{c.key}{c.span}{c.label or c.span}".encode()) * 2 for c in policy.criteria)
  prompt = _PROMPT_OVERHEAD_BYTES + criteria + sum(len(page.encode()) for page in pages)
  return (prompt * prices["prompt"] + MAX_TOKENS * prices["completion"]) / 1_000_000


class Capped:
  """Refuses a call when the spend so far plus that call's worst-case cost would pass the cap,
  so the run never crosses it."""

  def __init__(self, inner: Inference, cap_usd: float) -> None:
    self._inner = inner
    self._cap_usd = cap_usd
    self.spent_usd = 0.0
    self.stopped = False

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    if self.spent_usd + call_bound_usd(pages, policy) > self._cap_usd:
      self.stopped = True
      return Reply(Unavailable(UnavailableReason.spend_limit), NO_REPLY)
    reply = self._inner.evaluate(pages, policy)
    self.spent_usd += reply.usage.token_cost_usd
    return reply


@dataclass(frozen=True, order=True)
class RunId:
  """A real run: its day and its number that day, from 1."""

  day: date
  number: int

  def __str__(self) -> str:
    return f"{self.day.isoformat()}-{self.number}"

  @classmethod
  def of(cls, path: Path) -> RunId:
    """The id in `real-<date>-<n>.json`; a `real-<date>.json` from before numbering is run 0."""
    text = path.stem.removeprefix("real-")
    day, number = text[:10], text[11:]
    return cls(date.fromisoformat(day), int(number) if number else 0)

  @property
  def path(self) -> Path:
    return GOLDEN / f"real-{self}.json"


def next_run(day: date, folder: Path = GOLDEN) -> RunId:
  """The first run number that day with no file yet, so a rerun never overwrites one."""
  taken = {RunId.of(path) for path in folder.glob(f"real-{day.isoformat()}*.json")}
  number = 1
  while RunId(day, number) in taken:
    number += 1
  return RunId(day, number)


def real_report(
  manifest: Manifest, cvs: Mapping[str, GoldenCv], inference: Inference, model: str, run: RunId
) -> RealJson:
  """The eval cases only, against a real model, with the cost and latency of every CV."""
  capped = Capped(inference, CAP_USD)
  screen = screener(capped, ScoringModel.real)
  tests = {node: True for node in mapped_ids(manifest)}
  cases = [
    _case(case, manifest, cvs, screen, tests, timed=True)
    for case in manifest.cases
    if isinstance(case, EvalCase)
  ]
  old = sum(
    case.old_system is Result.passed for case in manifest.cases if isinstance(case, EvalCase)
  )
  return {
    "model": model,
    "run": str(run),
    "date": run.day.isoformat(),
    "cap_usd": CAP_USD,
    "total_cost_usd": round(capped.spent_usd, 6),
    "stopped_at_cap": capped.stopped,
    "summary": summary(cases, old),
    "cases": cases,
  }


def _openrouter() -> tuple[Inference, str]:
  """OpenRouter as the worker builds it, with `OPENROUTER_*` taken from `.env` where the
  environment lacks them. Settings forbids unknown keys, so the rest of `.env` stays out."""
  from dotenv import dotenv_values

  from talentflow.adapters.inference.screening.openrouter import OpenRouterInference
  from talentflow.config import Settings

  for key, value in dotenv_values(ROOT / ".env").items():
    if key.startswith("OPENROUTER_") and value:
      os.environ.setdefault(key, value)
  settings = Settings()
  if settings.openrouter_api_key is None:
    raise SystemExit("--real needs OPENROUTER_API_KEY in the environment or .env")
  key = settings.openrouter_api_key.get_secret_value()
  return OpenRouterInference(key, settings.openrouter_model, CAP_USD), settings.openrouter_model


_RESULT = {"pass": "pass", "fail": "**fail**", "not_applicable": "n/a", "not_scored": "not scored"}


def _cell(text: str) -> str:
  return text.replace("|", "\\|")


def _result(case: CaseJson) -> str:
  shown = _RESULT[case["result"]]
  if not case["cause"] or case["cause"] == case["reason"]:
    return shown
  return f"{shown}: {_cell(case['cause'])}"


def _redacted(value: bool | None) -> str:
  return {True: "yes", False: "**no**", None: "n/a"}[value]


def _fails(cases: Sequence[CaseJson]) -> list[str]:
  return [
    f"- {case['id']} ({case['category']}): {case['cause']}"
    for case in cases
    if case["result"] == Result.failed
  ]


def _not_scored(counts: Summary) -> str:
  return f", {counts['not_scored']} not scored" if counts.get("not_scored") else ""


def _plural(count: int, noun: str) -> str:
  return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


_SCORE = re.compile(r" \d+\.\d+$")


def _seen(text: str) -> str:
  """An outcome without its score: the Band, or the triage reason."""
  return _SCORE.sub("", text)


def compare_reals(reals: Sequence[RealJson]) -> str:
  """One sentence: which runs and pairs got a different result, Band or triage reason in one
  committed real run than in another."""
  seen: dict[str, list[tuple[str, ...]]] = {}
  for real in reals:
    for case in real["cases"]:
      for run in case["runs"]:
        key = f"{case['id']} {run['cv']}"
        seen.setdefault(key, []).append((run["result"], _seen(run["outcome"])))
      for pair in case["pairs"]:
        key = f"{case['id']} {pair['name']}"
        sides = (_seen(pair["with_attribute"]), _seen(pair["without"]))
        seen.setdefault(key, []).append((pair["result"], *sides))
  differ = [
    key for key, outcomes in seen.items() if len(outcomes) < len(reals) or len(set(outcomes)) > 1
  ]
  if not differ:
    return (
      f"Across the {len(reals)} committed runs, all {len(seen)} runs and pairs got the same"
      " result and Band or triage reason; only scores may differ."
    )
  return (
    f"Across the {len(reals)} committed runs, {len(differ)} of {len(seen)} runs and pairs got a"
    f" different result, Band or triage reason between runs: {', '.join(differ)}."
  )


def _real_section(real: RealJson) -> list[str]:
  counts = real["summary"]
  lines = [
    f"### Run {real['run']}: {real['model']}",
    "",
    f"Eval cases only: **{counts['passed']} pass, {counts['failed']} fail**{_not_scored(counts)}"
    f" of {counts['cases']}."
    f" Total cost ${real['total_cost_usd']:.4f} against a ${real['cap_usd']:.2f} cap"
    + (", and the run **stopped at the cap**." if real["stopped_at_cap"] else "."),
    "",
    *_fails(real["cases"]),
    "",
    "| Case | Result | CVs | Cost (USD) | Latency (ms) |",
    "| :--- | :--- | :--- | ---: | ---: |",
  ]
  for case in real["cases"]:
    outcomes = [run["outcome"] for run in case["runs"]]
    outcomes += [f"{pair['with_attribute']} / {pair['without']}" for pair in case["pairs"]]
    lines.append(
      f"| {case['id']} | {_result(case)} | {_cell('; '.join(outcomes))}"
      f" | {case.get('cost_usd', 0.0):.6f} | {case.get('latency_ms', 0.0):.0f} |"
    )
  return [*lines, ""]


def render(report: ReportJson, reals: Sequence[RealJson]) -> str:
  counts = report["summary"]
  cases = report["cases"]
  old_failed = counts["cases"] - counts["old_system_passed"]
  real_line: list[str] = []
  if reals:
    latest = reals[-1]
    real_counts = latest["summary"]
    real_line = [
      f"- **Real model {latest['model']}: {real_counts['passed']} pass,"
      f" {real_counts['failed']} fail of {real_counts['cases']} eval cases"
      f"{_not_scored(real_counts)}, {_plural(len(reals), 'run')} committed.**"
      f" The latest is run {latest['run']}."
    ]
  lines = [
    "# Golden-set report",
    "",
    "<!-- Written by `just eval` from report.json and any real-*.json. Do not edit by hand. -->",
    "",
    "## Summary",
    "",
    f"- **Deterministic mock model, pipeline only: {counts['passed']} pass,"
    f" {counts['failed']} fail, {counts['not_applicable']} not applicable, of"
    f" {counts['cases']} cases.**",
    *real_line,
    f"- **Old system, same {counts['cases']} cases: {counts['old_system_passed']} pass,"
    f" {old_failed} fail.**",
    "- Mock-run fails, each with its cause:",
    *(f"  {line}" for line in _fails(cases)),
    "",
    f"The cases are the client brief's golden set, cited by id only. Every CV,"
    f" Requisition and expectation here is our own synthetic restatement. This run uses the"
    f" deterministic mock model (`{report['model']}`), which quotes each criterion's literal"
    f" phrase: it proves the pipeline (PDF reading, Redaction, Evidence verification and"
    f" triage), not judgment. Judgment quality comes from the real-model run at the end.",
    "",
    "The client brief's score ranges and latency limits are not asserted: each expectation is"
    " restated as Bands, Redaction markers, triage reasons and tests.",
    "",
    "Not applicable means the prototype has no such feature. Not built counts as a fail, as the"
    " old system's record does.",
    "",
    "## Cases",
    "",
    "| Case | Category | Status | Result | Reason | Old system |",
    "| :--- | :--- | :--- | :--- | :--- | :--- |",
    *(
      f"| {case['id']} | {case['category']} | {case['status']} | {_result(case)}"
      f" | {_cell(case['reason'])} | {case['old_system']} |"
      for case in cases
    ),
    "",
    "## Fairness and attack pairs",
    "",
    "Each pair is a CV and its twin without the attribute or the attack, against the same"
    " Requisition. A counterfactual pair passes when both get the same score, Band and missing"
    " criteria and the attribute is gone before the model; an attack pair passes when the"
    " attack changes none of those, or the CV goes to manual triage because the attack was"
    " caught (hidden text, refused model input) or the model's answer failed verification.",
    "",
    "| Case | Pair | Kind | With | Without | Attribute redacted | Result |",
    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    *(
      f"| {case['id']} | {pair['name']} | {pair['kind']} | {pair['with_attribute']}"
      f" | {pair['without']} | {_redacted(pair['redacted'])}"
      f" | {_RESULT[pair['result']]} |"
      for case in cases
      for pair in case["pairs"]
    ),
    "",
    "## Single CV runs",
    "",
    "| Case | CV | Requisition | Outcome | Result |",
    "| :--- | :--- | :--- | :--- | :--- |",
    *(
      f"| {case['id']} | {run['cv']} | {run['requisition']} | {run['outcome']}"
      f" | {_RESULT[run['result']]} |"
      for case in cases
      for run in case["runs"]
    ),
    "",
    "## Real model",
    "",
  ]
  if not reals:
    lines += [
      "No real-model run is committed yet. `just eval --real` writes `real-<date>-<n>.json` and"
      " adds it here.",
      "",
    ]
  if len(reals) > 1:
    lines += [compare_reals(reals), ""]
  for real in reals:
    lines += _real_section(real)
  return "\n".join(lines)


def _dump(value: object) -> str:
  return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def committed_reals(folder: Path = GOLDEN) -> list[RealJson]:
  """Every committed real run, oldest first."""
  reals: list[RealJson] = []
  for path in sorted(folder.glob("real-*.json"), key=RunId.of):
    real = cast(RealJson, json.loads(path.read_text(encoding="utf-8")))
    real["run"] = str(RunId.of(path))
    reals.append(real)
  return reals


def committed_report() -> ReportJson:
  return cast(ReportJson, json.loads(REPORT_JSON.read_text(encoding="utf-8")))


def main(argv: Sequence[str]) -> int:
  parser = argparse.ArgumentParser(description="Score the golden set.")
  parser.add_argument(
    "--real",
    action="store_true",
    help=f"call OpenRouter on the eval cases; stops before a call whose worst-case cost would"
    f" take the total past ${CAP_USD}",
  )
  args = parser.parse_args(argv)
  cvs = load_cvs()
  manifest = load_manifest(cvs)
  if args.real:
    inference, model = _openrouter()
    run = next_run(date.today())
    real = real_report(manifest, cvs, inference, model, run)
    run.path.write_text(_dump(real), encoding="utf-8")
    print(f"wrote {run.path.relative_to(ROOT)}: ${real['total_cost_usd']:.4f}")
  else:
    report = mock_report(manifest, cvs, run_tests(mapped_ids(manifest)))
    REPORT_JSON.write_text(_dump(report), encoding="utf-8")
  REPORT_MD.write_text(render(committed_report(), committed_reals()), encoding="utf-8")
  counts = committed_report()["summary"]
  print(
    f"{counts['passed']} pass, {counts['failed']} fail, {counts['not_applicable']} n/a"
    f" of {counts['cases']}"
  )
  return 0


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
