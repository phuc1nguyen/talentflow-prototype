"""Deterministic Evaluation of model-safe pages against versioned literal criteria."""

import re
from dataclasses import dataclass
from typing import cast
from unicodedata import normalize

from talentflow.core.screening.model import Band

_INVALID_TEXT = re.compile(r"[\x00\ud800-\udfff]")


class InvalidEvaluationInput(ValueError):
  """A malformed or empty input cannot produce an Evaluation."""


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

  def __post_init__(self) -> None:
    if not (_valid_text(self.key) and self.key.strip()):
      raise InvalidEvaluationInput("Each criterion needs a key.")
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


@dataclass(frozen=True)
class Citation:
  criterion: str
  page: int
  start: int
  end: int
  excerpt: str


@dataclass(frozen=True)
class Evaluation:
  policy_version: str
  score: float
  band: Band
  matched: tuple[Citation, ...]
  missing: tuple[str, ...]


def evaluate(pages: tuple[str, ...], policy: EvaluationPolicy) -> Evaluation:
  """Match each criterion once, in original page order and NFC Unicode coordinates."""
  if not all(_valid_text(page) for page in _items(pages)):
    raise InvalidEvaluationInput("Each model-safe page must contain valid Unicode text.")
  if not any(page.strip() for page in pages):
    raise InvalidEvaluationInput("At least one model-safe page must contain text.")

  normalized_pages = tuple(normalize("NFC", page) for page in pages)
  matched: list[Citation] = []
  missing: list[str] = []
  matched_points = 0
  for criterion in policy.criteria:
    for number, page in enumerate(normalized_pages, 1):
      start = page.find(criterion.span)
      if start >= 0:
        end = start + len(criterion.span)
        matched.append(Citation(criterion.key, number, start, end, page[start:end]))
        matched_points += criterion.points
        break
    else:
      missing.append(criterion.key)

  total_points = sum(criterion.points for criterion in policy.criteria)
  if matched_points * 100 >= 75 * total_points:
    band = Band.shortlist
  elif matched_points * 100 >= 45 * total_points:
    band = Band.review
  else:
    band = Band.triage
  return Evaluation(policy.ref, matched_points / total_points, band, tuple(matched), tuple(missing))
