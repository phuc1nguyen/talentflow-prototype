"""Recruiter review is independent of the advisory Evaluation."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from talentflow.core.screening.inference import Evaluation
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import JobStatus
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  SourceShortlistId,
  TenantId,
)

MAX_RATIONALE_LENGTH = 1000
MIN_REASONED_RATIONALE_LENGTH = 20
REASONED_BANDS = frozenset({Band.low, Band.insufficient})


class Decision(StrEnum):
  shortlist = "shortlist"
  hold = "hold"


class ReviewFailure(StrEnum):
  unavailable = "unavailable"
  conflict = "conflict"
  release_refused = "release_refused"


def review_rationale(value: str) -> str:
  rationale = value.strip()
  if not 0 < len(rationale) <= MAX_RATIONALE_LENGTH or "\x00" in rationale:
    raise ValueError("Enter a rationale of up to 1,000 characters.")
  return rationale


class RationaleTooShort(ValueError):
  """A Disposition for a low or insufficient Evaluation needs a written reason."""


def disposition_rationale(value: str, band: Band) -> str:
  rationale = review_rationale(value)
  if band in REASONED_BANDS and len(rationale) < MIN_REASONED_RATIONALE_LENGTH:
    raise RationaleTooShort(
      f"This Evaluation is {band}: enter a rationale of at least "
      f"{MIN_REASONED_RATIONALE_LENGTH} characters for any decision."
    )
  return rationale


@dataclass(frozen=True)
class Disposition:
  revision: int
  decision: Decision
  rationale: str
  actor: ActorId
  recorded_at: datetime


@dataclass(frozen=True)
class Approval:
  shortlist: SourceShortlistId
  revision: int
  tenant: TenantId
  candidate: CandidateId
  pod: ClientPodId | None
  tier: ConfidentialityTier
  actor: ActorId
  rationale: str
  approved_at: datetime


class ScreeningApprovals(Protocol):
  """Approve the explicitly selected, in-scope Screening revision."""

  def approve(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    job_id: JobId,
    expected_revision: int,
    rationale: str,
  ) -> Approval | ReviewFailure: ...


@dataclass(frozen=True)
class JobRecord:
  """A Screening Job as the system of record holds it, apart from any model output."""

  job: JobStatus
  candidate: CandidateId
  pod: ClientPodId | None
  tier: ConfidentialityTier
  queued_at: datetime


@dataclass(frozen=True)
class JobSummary:
  record: JobRecord
  band: Band | None
  score: float | None


@dataclass(frozen=True)
class JobReview:
  record: JobRecord
  evaluation: Evaluation | None
  shortlist: SourceShortlistId
  disposition: Disposition | None
  approval: Approval | None
