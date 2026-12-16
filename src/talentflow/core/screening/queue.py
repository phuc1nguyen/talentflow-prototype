"""Screening work can be leased and completed through this port."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from talentflow.core.screening.inference import Evaluation
from talentflow.core.tenancy import ActorId, CandidateId, JobId, RecruiterScope


class JobState(StrEnum):
  queued = "queued"
  running = "running"
  completed = "completed"
  triage = "triage"


class TriageReason(StrEnum):
  input_unavailable = "input_unavailable"
  unreadable_pdf = "unreadable_pdf"
  model_input_refused = "model_input_refused"
  invalid_model_input = "invalid_model_input"
  model_output_malformed = "model_output_malformed"
  model_score_out_of_range = "model_score_out_of_range"
  model_evidence_not_on_page = "model_evidence_not_on_page"
  model_unknown_criterion = "model_unknown_criterion"
  model_unavailable = "model_unavailable"
  attempts_exhausted = "attempts_exhausted"


@dataclass(frozen=True)
class JobStatus:
  id: JobId
  status: JobState
  attempt: int
  triage_reason: TriageReason | None


@dataclass(frozen=True)
class ClaimedJob:
  id: JobId
  candidate: CandidateId
  requester: ActorId
  scope: RecruiterScope
  token: UUID
  attempt: int


type JobOutcome = Evaluation | TriageReason


class JobQueue(Protocol):
  def claim(self, poll_scope: RecruiterScope) -> ClaimedJob | None:
    """Commit one lease in the given Tenant and exact Client Pod, if eligible work exists."""
    ...

  def finish(self, claim: ClaimedJob, outcome: JobOutcome) -> bool:
    """Commit the outcome under the original requester scope if the lease is still active."""
    ...
