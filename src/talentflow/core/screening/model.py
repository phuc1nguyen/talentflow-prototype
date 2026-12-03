"""The screening domain model."""

from enum import StrEnum


class Band(StrEnum):
  """Where an Evaluation lands for human review."""

  shortlist = "shortlist"
  review = "review"
  triage = "triage"
