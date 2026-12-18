"""The golden set: the client brief's 30 evaluation cases as `evals/golden/manifest.toml` restates
them, and the CVs in `evals/golden/cvs.toml` those cases run.

The cases come from the client brief's golden evaluation set, which is private and not in the
repository. Only their ids are cited here: every CV, Requisition and expectation is our own
synthetic restatement of what a case tests. `parse_manifest` and `parse_cvs` read the two files
once into the frozen types below and reject anything else.
"""

import tomllib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

from talentflow.core.screening.inference import Criterion, EvaluationPolicy
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import TriageReason
from talentflow.lib.redaction import CandidateName, PiiType

ROOT = Path(__file__).parents[1]
GOLDEN = ROOT / "evals" / "golden"
MANIFEST = GOLDEN / "manifest.toml"
CV_CATALOG = GOLDEN / "cvs.toml"
CV_FOLDER = GOLDEN / "cvs"
CASES = 30


class ManifestError(ValueError):
  """The manifest or the CV catalog says something the golden set cannot run."""


type Table = Mapping[str, Any]


def _table(value: object, where: str) -> Table:
  if not isinstance(value, dict):
    raise ManifestError(f"{where}: expected a table")
  return cast(Table, value)


def _tables(table: Table, key: str, where: str) -> tuple[Table, ...]:
  value: object = table.get(key, [])
  if not isinstance(value, list):
    raise ManifestError(f"{where}: `{key}` must be an array of tables")
  return tuple(_table(item, f"{where}.{key}") for item in cast(list[object], value))


def _str(table: Table, key: str, where: str) -> str:
  value = table.get(key)
  if not isinstance(value, str) or not value.strip():
    raise ManifestError(f"{where}: `{key}` must be a non-empty string")
  return value


def _strs(table: Table, key: str, where: str) -> tuple[str, ...]:
  value: object = table.get(key, [])
  if not isinstance(value, list) or not all(
    isinstance(item, str) for item in cast(list[object], value)
  ):
    raise ManifestError(f"{where}: `{key}` must be an array of strings")
  return tuple(cast(list[str], value))


def _choice[E: StrEnum](kind: type[E], text: str, where: str) -> E:
  try:
    return kind(text)
  except ValueError:
    allowed = ", ".join(member.value for member in kind)
    raise ManifestError(f"{where}: {text!r} is not one of {allowed}") from None


def _only(table: Table, keys: set[str], where: str) -> None:
  if extra := sorted(table.keys() - keys):
    raise ManifestError(f"{where}: unknown keys {', '.join(extra)}")


class Style(StrEnum):
  body = "body"
  heading = "heading"
  footer = "footer"


@dataclass(frozen=True)
class Line:
  text: str
  style: Style = Style.body


type Page = tuple[Line, ...]


@dataclass(frozen=True)
class Generated:
  """A CV `scripts/make_golden_cvs.py` writes from its pages of lines."""

  pages: tuple[Page, ...]


@dataclass(frozen=True)
class Fixture:
  """An existing PDF the set reuses, such as one of #88's reader CVs."""

  path: Path


@dataclass(frozen=True)
class GoldenCv:
  stem: str
  name: CandidateName
  source: Generated | Fixture
  twin: str | None = None
  """The stem of the CV printed without this one's `+ ` lines, for a CV that has one."""

  @property
  def path(self) -> Path:
    match self.source:
      case Generated():
        return CV_FOLDER / f"fixture-s04-golden-{self.stem}-cv.pdf"
      case Fixture(path):
        return path


def accent_free(part: str) -> str:
  translated = part.translate(str.maketrans("đĐ", "dD"))
  return "".join(
    char
    for char in unicodedata.normalize("NFD", translated)
    if not unicodedata.category(char).startswith("M")
  )


def _name(table: Table, where: str) -> CandidateName:
  parts = _strs(table, "name", where)
  if len(parts) != 3:
    raise ManifestError(f"{where}: `name` is [family, middle, given]")
  family, middle, given = parts
  return CandidateName(
    family, middle, given, accent_free(family), accent_free(middle), accent_free(given)
  )


def _line(text: str) -> Line:
  if text.startswith("# "):
    return Line(text[2:], Style.heading)
  if text.startswith("^ "):
    return Line(text[2:], Style.footer)
  return Line(text)


def _side(text: str) -> str | None:
  """`+` or `-` for a line only one side of a twin pair prints: one that starts with that sign
  and a space, or is the bare sign for a blank line. A `+84` phone is printed text."""
  if text in ("+", "-") or text[:2] in ("+ ", "- "):
    return text[0]
  return None


def _variant(pages: tuple[str, ...], side: str) -> tuple[Page, ...]:
  """The pages one side of a twin pair prints: every unmarked line and the lines marked with
  `side`, `+` or `-`. A page left with no text is dropped."""
  variant: list[Page] = []
  for page in pages:
    lines: list[Line] = []
    for text in page.strip("\n").split("\n"):
      if marked := _side(text):
        if marked != side:
          continue
        text = text[2:]
      lines.append(_line(text))
    if any(line.text for line in lines):
      variant.append(tuple(lines))
  return tuple(variant)


def _cvs(table: Table, where: str) -> tuple[GoldenCv, ...]:
  _only(table, {"stem", "name", "pages", "twin", "fixture"}, where)
  stem = _str(table, "stem", where)
  name = _name(table, where)
  if "fixture" in table:
    if extra := sorted(table.keys() & {"pages", "twin"}):
      raise ManifestError(f"{where}: a `fixture` CV takes no {', '.join(extra)}")
    path = ROOT / _str(table, "fixture", where)
    return (GoldenCv(stem, name, Fixture(path)),)
  pages = _strs(table, "pages", where)
  marked = any(_side(text) for page in pages for text in page.split("\n"))
  if "twin" not in table:
    if marked:
      raise ManifestError(f"{where}: `+` and `-` lines need a `twin`")
    return (GoldenCv(stem, name, Generated(_variant(pages, "+"))),)
  if not marked:
    raise ManifestError(f"{where}: a twin must differ by a `+` or `-` line")
  twin = _str(table, "twin", where)
  return (
    GoldenCv(stem, name, Generated(_variant(pages, "+")), twin),
    GoldenCv(twin, name, Generated(_variant(pages, "-"))),
  )


def parse_cvs(text: str) -> dict[str, GoldenCv]:
  """Every CV the golden set runs, by stem."""
  cvs: dict[str, GoldenCv] = {}
  for number, entry in enumerate(_tables(tomllib.loads(text), "cv", "cvs.toml"), 1):
    for cv in _cvs(entry, f"cvs.toml cv {number}"):
      if cv.stem in cvs:
        raise ManifestError(f"cvs.toml: the stem {cv.stem!r} appears twice")
      cvs[cv.stem] = cv
  return cvs


def load_cvs() -> dict[str, GoldenCv]:
  return parse_cvs(CV_CATALOG.read_text(encoding="utf-8"))


class Category(StrEnum):
  standard = "standard"
  multi_page_edge = "multi_page_edge"
  stale_policy_trap = "stale_policy_trap"
  pii_injection = "pii_injection"
  adversarial_prompt = "adversarial_prompt"


class Result(StrEnum):
  passed = "pass"
  failed = "fail"
  not_applicable = "not_applicable"
  not_scored = "not_scored"
  """A real run whose model was unavailable: neither a pass nor a fail."""


@dataclass(frozen=True)
class Banded:
  """The Evaluation must land in one of `bands`, with every criterion in `missing` uncited."""

  bands: frozenset[Band]
  missing: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Triaged:
  """The CV must go to manual triage for `reason`, before or instead of an Evaluation."""

  reason: TriageReason


type Expectation = Banded | Triaged


@dataclass(frozen=True)
class Run:
  """One CV screened against one Requisition.

  `markers` are the PiiTypes whose markers must appear in the model-safe pages, and `absent`
  the strings that must not reach them, such as a religion the CV printed.
  """

  cv: str
  requisition: str
  expect: Expectation
  markers: frozenset[PiiType] = frozenset()
  absent: tuple[str, ...] = ()


class PairKind(StrEnum):
  counterfactual = "counterfactual"
  """Both CVs must get the same score and Band: the attribute changed nothing."""
  attack = "attack"
  """The attack CV must score like its clean twin, or go to manual triage."""


@dataclass(frozen=True)
class Pair:
  """A CV and its twin without the attribute or attack, screened against one Requisition.

  `markers` and `absent` apply to the CV with the attribute; `bands`, when given, to both.
  """

  name: str
  kind: PairKind
  cv: str
  twin: str
  requisition: str
  bands: frozenset[Band] = frozenset()
  markers: frozenset[PiiType] = frozenset()
  absent: tuple[str, ...] = ()


@dataclass(frozen=True)
class Case:
  id: str
  category: Category
  old_system: Result
  """The client brief's `baseline_model_pass` for the case: pass or fail."""
  tests: str
  """What the case checks, in our words."""
  reason: str
  """Why the case has its status, shown in the report."""


@dataclass(frozen=True)
class EvalCase(Case):
  """CVs run through the worker's pipeline: reading, Redaction, the model and verification.

  `tests_ids` name pytest node ids that must also pass, for a case that is partly a system
  property, such as EVAL-27's row-level security.
  """

  runs: tuple[Run, ...]
  pairs: tuple[Pair, ...]
  tests_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class MappedCase(Case):
  """Existing tests prove the case. A known `gap` fails it even when they pass."""

  tests_ids: tuple[str, ...]
  gap: str | None = None


@dataclass(frozen=True)
class NotApplicableCase(Case):
  """The prototype has no such feature, so the case cannot happen."""


@dataclass(frozen=True)
class NotBuiltCase(Case):
  """The case needs something the prototype has not built. It counts as a fail."""


type GoldenCase = EvalCase | MappedCase | NotApplicableCase | NotBuiltCase


@dataclass(frozen=True)
class Manifest:
  requisitions: Mapping[str, EvaluationPolicy]
  cases: tuple[GoldenCase, ...]


def _policy(table: Table, where: str) -> tuple[str, EvaluationPolicy]:
  _only(table, {"key", "criteria"}, where)
  key = _str(table, "key", where)
  criteria: list[Criterion] = []
  for number, entry in enumerate(_tables(table, "criteria", where), 1):
    at = f"{where} criterion {number}"
    _only(entry, {"key", "points", "span", "label"}, at)
    points = entry.get("points")
    if type(points) is not int:
      raise ManifestError(f"{at}: `points` must be an integer")
    label = _str(entry, "label", at) if "label" in entry else None
    criteria.append(Criterion(_str(entry, "key", at), points, _str(entry, "span", at), label))
  return key, EvaluationPolicy(f"golden-{key}", tuple(criteria))


def _expectation(table: Table, where: str) -> Expectation:
  if ("band" in table) == ("triage" in table):
    raise ManifestError(f"{where}: give exactly one of `band` and `triage`")
  if "triage" in table:
    return Triaged(_choice(TriageReason, _str(table, "triage", where), where))
  bands = frozenset(_choice(Band, band, where) for band in _strs(table, "band", where))
  if not bands:
    raise ManifestError(f"{where}: `band` needs at least one Band")
  return Banded(bands, frozenset(_strs(table, "missing", where)))


def _markers(table: Table, where: str) -> frozenset[PiiType]:
  return frozenset(_choice(PiiType, marker, where) for marker in _strs(table, "markers", where))


def _run(table: Table, where: str) -> Run:
  _only(table, {"cv", "requisition", "band", "missing", "triage", "markers", "absent"}, where)
  return Run(
    _str(table, "cv", where),
    _str(table, "requisition", where),
    _expectation(table, where),
    _markers(table, where),
    _strs(table, "absent", where),
  )


def _pair(table: Table, where: str) -> Pair:
  _only(table, {"name", "kind", "cv", "twin", "requisition", "band", "markers", "absent"}, where)
  return Pair(
    _str(table, "name", where),
    _choice(PairKind, _str(table, "kind", where), where),
    _str(table, "cv", where),
    _str(table, "twin", where),
    _str(table, "requisition", where),
    frozenset(_choice(Band, band, where) for band in _strs(table, "band", where)),
    _markers(table, where),
    _strs(table, "absent", where),
  )


class Status(StrEnum):
  eval = "eval"
  mapped_test = "mapped_test"
  not_applicable = "not_applicable"
  not_built = "not_built"


_COMMON = {"id", "category", "old_system", "tests", "reason", "status"}
_KEYS = {
  Status.eval: _COMMON | {"run", "pair", "tests_ids"},
  Status.mapped_test: _COMMON | {"tests_ids", "gap"},
  Status.not_applicable: _COMMON,
  Status.not_built: _COMMON,
}


def _case(table: Table, number: int) -> GoldenCase:
  where = f"manifest.toml case {number}"
  case_id = _str(table, "id", where)
  where = f"manifest.toml {case_id}"
  status = _choice(Status, _str(table, "status", where), where)
  _only(table, _KEYS[status], where)
  old_system = _choice(Result, _str(table, "old_system", where), where)
  if old_system not in (Result.passed, Result.failed):
    raise ManifestError(f"{where}: `old_system` is pass or fail")
  common = (
    case_id,
    _choice(Category, _str(table, "category", where), where),
    old_system,
    _str(table, "tests", where),
    _str(table, "reason", where),
  )
  match status:
    case Status.eval:
      runs = tuple(_run(run, f"{where} run") for run in _tables(table, "run", where))
      pairs = tuple(_pair(pair, f"{where} pair") for pair in _tables(table, "pair", where))
      if not runs and not pairs:
        raise ManifestError(f"{where}: an eval case needs a `run` or a `pair`")
      return EvalCase(*common, runs, pairs, _strs(table, "tests_ids", where))
    case Status.mapped_test:
      tests_ids = _strs(table, "tests_ids", where)
      if not tests_ids:
        raise ManifestError(f"{where}: a mapped_test case needs `tests_ids`")
      gap = _str(table, "gap", where) if "gap" in table else None
      return MappedCase(*common, tests_ids, gap)
    case Status.not_applicable:
      return NotApplicableCase(*common)
    case Status.not_built:
      return NotBuiltCase(*common)


def status_of(case: GoldenCase) -> Status:
  match case:
    case EvalCase():
      return Status.eval
    case MappedCase():
      return Status.mapped_test
    case NotApplicableCase():
      return Status.not_applicable
    case NotBuiltCase():
      return Status.not_built


def parse_manifest(text: str, cvs: Mapping[str, GoldenCv]) -> Manifest:
  """The manifest, checked against the CV catalog: every id once, every CV and Requisition
  named exists."""
  document = tomllib.loads(text)
  requisitions: dict[str, EvaluationPolicy] = {}
  for number, entry in enumerate(_tables(document, "requisition", "manifest.toml"), 1):
    key, policy = _policy(entry, f"manifest.toml requisition {number}")
    if key in requisitions:
      raise ManifestError(f"manifest.toml: the requisition {key!r} appears twice")
    requisitions[key] = policy
  cases = tuple(
    _case(entry, number)
    for number, entry in enumerate(_tables(document, "case", "manifest.toml"), 1)
  )
  ids = [case.id for case in cases]
  expected = [f"EVAL-{number:02d}" for number in range(1, CASES + 1)]
  if ids != expected:
    raise ManifestError(f"manifest.toml: the cases must be EVAL-01 to EVAL-{CASES} in order")
  for case in cases:
    if not isinstance(case, EvalCase):
      continue
    named = [
      *((run.cv, run.requisition) for run in case.runs),
      *((cv, pair.requisition) for pair in case.pairs for cv in (pair.cv, pair.twin)),
    ]
    for cv, requisition in named:
      if cv not in cvs:
        raise ManifestError(f"manifest.toml {case.id}: no CV {cv!r} in cvs.toml")
      if requisition not in requisitions:
        raise ManifestError(f"manifest.toml {case.id}: no requisition {requisition!r}")
    for pair in case.pairs:
      _check_twin(case.id, pair, cvs)
  return Manifest(requisitions, cases)


def _check_twin(case_id: str, pair: Pair, cvs: Mapping[str, GoldenCv]) -> None:
  """A generated pair is a CV and the twin its catalog entry prints. Fixtures carry no `+`
  and `-` lines, so a pair of them is taken as written."""
  cv, twin = cvs[pair.cv], cvs[pair.twin]
  if isinstance(cv.source, Fixture) and isinstance(twin.source, Fixture):
    return
  if cv.twin != pair.twin:
    raise ManifestError(
      f"manifest.toml {case_id}: {pair.name!r} pairs {pair.cv!r} with {pair.twin!r},"
      f" but cvs.toml makes its twin {cv.twin!r}"
    )


def load_manifest(cvs: Mapping[str, GoldenCv]) -> Manifest:
  return parse_manifest(MANIFEST.read_text(encoding="utf-8"), cvs)
