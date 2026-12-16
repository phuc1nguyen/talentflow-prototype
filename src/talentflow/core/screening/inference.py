"""The Inference port and the rules every adapter's result must pass to become an Evaluation."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, cast
from unicodedata import normalize

from talentflow.core.screening.model import Band

_INVALID_TEXT = re.compile(r"[\x00\ud800-\udfff]")


class InvalidEvaluationInput(ValueError):
  """A malformed policy or page cannot be sent for Evaluation."""


def _valid_text(value: object) -> bool:
  return isinstance(value, str) and _INVALID_TEXT.search(value) is None


def _nonnegative_integer(value: object) -> bool:
  return type(value) is int and value >= 0


def _items(value: object) -> tuple[object, ...]:
  if not isinstance(value, tuple):
    raise InvalidEvaluationInput("Pages and criteria must be immutable sequences.")
  return cast("tuple[object, ...]", value)


@dataclass(frozen=True)
class Criterion:
  key: str
  points: int
  span: str
  label: str | None = None

  def __post_init__(self) -> None:
    if not (_valid_text(self.key) and self.key.strip()):
      raise InvalidEvaluationInput("Each criterion needs a key.")
    if self.label is not None and not (_valid_text(self.label) and self.label.strip()):
      raise InvalidEvaluationInput("A criterion label, when given, needs text.")
    if not _nonnegative_integer(self.points):
      raise InvalidEvaluationInput("Criterion points must be nonnegative integers.")
    if not (_valid_text(self.span) and self.span.strip()):
      raise InvalidEvaluationInput("Each criterion needs a literal evidence span.")
    object.__setattr__(self, "span", normalize("NFC", self.span))


@dataclass(frozen=True)
class EvaluationPolicy:
  ref: str
  criteria: tuple[Criterion, ...]

  def __post_init__(self) -> None:
    if not (_valid_text(self.ref) and self.ref.strip()):
      raise InvalidEvaluationInput("A policy version is required.")
    if not all(isinstance(criterion, Criterion) for criterion in _items(self.criteria)):
      raise InvalidEvaluationInput("Each policy entry must be a criterion.")
    if len({criterion.key for criterion in self.criteria}) != len(self.criteria):
      raise InvalidEvaluationInput("Criterion keys must be distinct.")
    if sum(criterion.points for criterion in self.criteria) <= 0:
      raise InvalidEvaluationInput("Total criterion points must be positive.")


def valid_model_input(pages: tuple[str, ...]) -> bool:
  """Whether the model-safe pages are valid Unicode and at least one has text."""
  return all(_valid_text(page) for page in pages) and any(page.strip() for page in pages)


@dataclass(frozen=True)
class Evidence:
  """A quote the model cites for a criterion, on a one-based page of the model-safe text."""

  criterion: str
  page: int
  quote: str


@dataclass(frozen=True)
class Scored:
  score: float
  matched: tuple[Evidence, ...]
  model: str


class UnusableReason(StrEnum):
  malformed = "malformed"
  score_out_of_range = "score_out_of_range"
  evidence_not_on_page = "evidence_not_on_page"
  unknown_criterion = "unknown_criterion"


@dataclass(frozen=True)
class Unusable:
  reason: UnusableReason


class UnavailableReason(StrEnum):
  error = "error"
  timeout = "timeout"


@dataclass(frozen=True)
class Unavailable:
  reason: UnavailableReason


type InferenceResult = Scored | Unusable | Unavailable


class Inference(Protocol):
  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> InferenceResult:
    """Evaluate the `Profile.model` pages. A failure is Unusable or Unavailable, never a score."""
    ...


@dataclass(frozen=True)
class Evaluation:
  """The verified result, kept with the model-safe pages its Evidence was checked against."""

  policy_version: str
  score: float
  band: Band
  matched: tuple[Evidence, ...]
  missing: tuple[str, ...]
  model: str
  pages: tuple[str, ...] = field(repr=False)
  labels: dict[str, str] = field(default_factory=dict[str, str])
  """Each labeled criterion's label, from the policy the CV was screened under."""

  def label(self, criterion: str) -> str:
    """How a Recruiter reads a criterion key: its frozen label, else the key in words."""
    return self.labels.get(criterion) or criterion.replace("_", " ").capitalize()


@dataclass(frozen=True)
class Inferred:
  """The verified result for the model-safe pages, and how long the model took to return it."""

  result: Evaluation | Unusable | Unavailable
  page_count: int
  latency_ms: float


def band(score: float) -> Band:
  if score >= 0.80:
    return Band.strong
  if score >= 0.55:
    return Band.partial
  if score >= 0.30:
    return Band.low
  return Band.insufficient


def locate(quote: str, page: str) -> tuple[int, int] | None:
  """Where the quote first sits in the NFC form of the page, any run of whitespace matching any
  other. This is the rule `verify` holds Evidence to."""
  words = normalize("NFC", quote).split()
  if not words:
    return None
  found = re.search(r"\s+".join(map(re.escape, words)), normalize("NFC", page))
  return found.span() if found else None


def _on_page(evidence: Evidence, pages: tuple[str, ...]) -> bool:
  if not 1 <= evidence.page <= len(pages):
    return False
  return locate(evidence.quote, pages[evidence.page - 1]) is not None


def verify(
  scored: Scored, pages: tuple[str, ...], policy: EvaluationPolicy
) -> Evaluation | Unusable:
  """Hold any adapter's score to the 0..1 range and its quotes to the pages it was sent."""
  if not 0.0 <= scored.score <= 1.0:
    return Unusable(UnusableReason.score_out_of_range)
  keys = tuple(criterion.key for criterion in policy.criteria)
  if any(evidence.criterion not in keys for evidence in scored.matched):
    return Unusable(UnusableReason.unknown_criterion)
  if not all(_on_page(evidence, pages) for evidence in scored.matched):
    return Unusable(UnusableReason.evidence_not_on_page)
  cited = {evidence.criterion for evidence in scored.matched}
  return Evaluation(
    policy.ref,
    scored.score,
    band(scored.score),
    tuple(sorted(scored.matched, key=lambda evidence: keys.index(evidence.criterion))),
    tuple(key for key in keys if key not in cited),
    scored.model,
    pages,
    {criterion.key: criterion.label for criterion in policy.criteria if criterion.label},
  )
