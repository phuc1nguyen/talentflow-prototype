"""Recruiter review is independent of the advisory Evaluation."""

from collections.abc import Collection, Mapping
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
  """`cv_hidden` is set while another Client Pod's Exclusivity Lock holds the Candidate: the
  Evaluation then carries no CV pages and no Evidence quotes, only its Band and criteria."""

  record: JobRecord
  evaluation: Evaluation | None
  shortlist: SourceShortlistId
  disposition: Disposition | None
  approval: Approval | None
  cv_hidden: bool = False


@dataclass(frozen=True)
class JobSubject:
  """Who and what a Screening Job screens, as Intake holds them. `candidate_name` is None while
  another Client Pod's Exclusivity Lock hides the Candidate's full record."""

  candidate_name: str | None
  requisition_title: str


class JobSubjects(Protocol):
  def subjects(self, scope: RecruiterScope, jobs: Collection[JobId]) -> Mapping[JobId, JobSubject]:
    """The subject of each job in `jobs` that `scope` may read; any other job is absent."""
    ...
