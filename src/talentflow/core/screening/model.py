"""The screening domain model."""

from enum import StrEnum


class Band(StrEnum):
  """Where an Evaluation lands for human review."""

  strong = "strong"
  partial = "partial"
  low = "low"
  insufficient = "insufficient"


class ScoringModel(StrEnum):
  """The model a Screening Job asks to score its CV. The worker sends a CV out only for `real`,
  below Confidentiality Tier 3 and with a real model configured; otherwise the mock scores it."""

  mock = "mock"
  real = "real"
