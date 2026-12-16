"""The screening domain model."""

from enum import StrEnum


class Band(StrEnum):
  """Where an Evaluation lands for human review."""

  strong = "strong"
  partial = "partial"
  low = "low"
  insufficient = "insufficient"
