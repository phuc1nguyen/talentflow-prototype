"""Screening work can be leased and completed through this port."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from talentflow.core.screening.inference import (
  Evaluation,
  Inferred,
  Unavailable,
  Unusable,
  UnusableReason,
)
from talentflow.core.tenancy import (
  ActorId,
  AdminScope,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  TenantId,
)


class JobState(StrEnum):
  queued = "queued"
  running = "running"
  completed = "completed"
  triage = "triage"


class TriageReason(StrEnum):
  ai_disabled = "ai_disabled"
  input_unavailable = "input_unavailable"
  unreadable_pdf = "unreadable_pdf"
  hidden_text = "hidden_text"
  model_input_refused = "model_input_refused"
  invalid_model_input = "invalid_model_input"
  model_output_malformed = "model_output_malformed"
  model_score_out_of_range = "model_score_out_of_range"
  model_evidence_not_on_page = "model_evidence_not_on_page"
  model_unknown_criterion = "model_unknown_criterion"
  model_no_evidence = "model_no_evidence"
  model_unavailable = "model_unavailable"
  attempts_exhausted = "attempts_exhausted"


RETRYABLE = frozenset(
  {
    TriageReason.ai_disabled,
    TriageReason.model_unavailable,
    TriageReason.model_no_evidence,
    TriageReason.attempts_exhausted,
  }
)
"""The reasons an Admin may retry; any other fails the same way again. Migration 0008's
`admin_retry` policy holds the same list."""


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
  pod: ClientPodId | None
  tier: ConfidentialityTier


@dataclass(frozen=True)
class ExhaustedJob:
  """A job whose final lease expired, moved to manual triage as `attempts_exhausted`."""

  id: JobId
  candidate: CandidateId
  tenant: TenantId
  pod: ClientPodId | None
  tier: ConfidentialityTier


type JobOutcome = Evaluation | TriageReason
type Screened = Inferred | TriageReason


def _triage(unusable: Unusable) -> TriageReason:
  match unusable.reason:
    case UnusableReason.malformed:
      return TriageReason.model_output_malformed
    case UnusableReason.evidence_not_on_page:
      return TriageReason.model_evidence_not_on_page
    case UnusableReason.unknown_criterion:
      return TriageReason.model_unknown_criterion
    case UnusableReason.no_evidence:
      return TriageReason.model_no_evidence


def job_outcome(screened: Screened) -> JobOutcome:
  """What the queue records: the Evaluation, or why the job needs manual triage."""
  if isinstance(screened, TriageReason):
    return screened
  match screened.result:
    case Evaluation() as evaluation:
      return evaluation
    case Unusable() as unusable:
      return _triage(unusable)
    case Unavailable():
      return TriageReason.model_unavailable


class JobQueue(Protocol):
  def claim(self, poll_scope: RecruiterScope) -> ClaimedJob | ExhaustedJob | None:
    """Commit one lease in the given Tenant and exact Client Pod, if eligible work exists.

    A job whose final lease expired is moved to manual triage first and returned on its own.
    """
    ...

  def finish(self, claim: ClaimedJob, outcome: JobOutcome) -> bool:
    """Commit the outcome under the original requester scope if the lease is still active."""
    ...


@dataclass(frozen=True)
class QueueEntry:
  """One job as the Tenant's Admin sees it: operations only, nothing about the person."""

  id: JobId
  status: JobState
  attempt: int
  triage_reason: TriageReason | None
  pod: ClientPodId | None
  tier: ConfidentialityTier
  queued_at: datetime

  @property
  def retryable(self) -> bool:
    return self.status is JobState.triage and self.triage_reason in RETRYABLE


@dataclass(frozen=True)
class Retried:
  """A job an Admin sent back to the queue, with the triage it left, for the event."""

  id: JobId
  tenant: TenantId
  pod: ClientPodId | None
  tier: ConfidentialityTier
  reason: TriageReason


class TenantQueue(Protocol):
  """The Tenant's whole screening queue, for its Admin: every Client Pod and Confidentiality
  Tier."""

  def jobs(self, scope: AdminScope) -> tuple[QueueEntry, ...]:
    """Newest first."""
    ...

  def retry(self, scope: AdminScope, actor: ActorId, job: JobId) -> Retried | None:
    """Queue a job in manual triage for a `RETRYABLE` reason again, from attempt 0, and emit
    `screening.job_retried` once that commits. None, and no event, for any other job, and for an
    `ai_disabled` job while the Tenant's AI scoring is still off."""
    ...
