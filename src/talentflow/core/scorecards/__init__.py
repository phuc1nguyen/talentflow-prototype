"""Assignment-scoped panel review and debrief."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from talentflow.core.telemetry import RefKind
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  RecruiterScope,
  RequisitionId,
  ReviewerActorScope,
  TypedId,
)


class PanelId(TypedId):
  kind = RefKind.panel


class RubricId(TypedId):
  kind = RefKind.rubric


class InterviewId(TypedId):
  kind = RefKind.interview


class ScorecardId(TypedId):
  kind = RefKind.scorecard


DEFAULT_PANEL = PanelId("pan_3c6vz8k2")
MAX_REASON_LENGTH = 500


def clean_reason(reason: str) -> str:
  reason = reason.strip()
  if not reason or len(reason) > MAX_REASON_LENGTH or "\x00" in reason:
    raise ValueError("Enter a reason of 1 to 500 characters")
  return reason


@dataclass(frozen=True)
class RubricAnswer:
  rating: int
  reason: str

  def __post_init__(self) -> None:
    if type(self.rating) is not int or not 1 <= self.rating <= 5:
      raise ValueError("Choose a rating between 1 and 5")
    object.__setattr__(self, "reason", clean_reason(self.reason))


@dataclass(frozen=True)
class RubricResponses:
  evidence: RubricAnswer
  risk: RubricAnswer


@dataclass(frozen=True)
class Criterion:
  key: str
  label: str
  anchors: tuple[str, str, str]


@dataclass(frozen=True)
class Submission:
  id: ScorecardId
  actor: ActorId
  responses: RubricResponses
  submitted_at: datetime


class DebriefDecision(StrEnum):
  advance_for_next_internal_review = "advance_for_next_internal_review"
  hold_for_more_evidence = "hold_for_more_evidence"
  do_not_advance = "do_not_advance"

  @property
  def label(self) -> str:
    return self.value.replace("_", " ").capitalize()


@dataclass(frozen=True)
class Debrief:
  actor: ActorId
  decision: DebriefDecision
  reason: str
  recorded_at: datetime


@dataclass(frozen=True)
class PanelReview:
  panel_id: PanelId
  requisition_id: RequisitionId
  candidate_id: CandidateId
  interview_id: InterviewId
  completed_at: datetime
  candidate_label: str
  dossier: str
  rubric_id: RubricId
  rubric_revision: int
  criteria: tuple[Criterion, ...]
  submitted_count: int
  required_count: int
  revealed_at: datetime | None
  submissions: tuple[Submission, ...]
  debrief: Debrief | None


class ReviewUnavailable(Exception):
  """There is no actionable panel for this scope or collection is still pending."""


class ReviewConflict(Exception):
  """The rubric revision or immutable saved response differs from the requested write."""


class Scorecards(Protocol):
  def review(
    self,
    scope: ReviewerActorScope | RecruiterScope,
    panel_id: PanelId,
    *,
    recruiter_actor: ActorId | None = None,
  ) -> PanelReview: ...

  def submit(
    self, scope: ReviewerActorScope, panel_id: PanelId, revision: int, responses: RubricResponses
  ) -> Submission: ...

  def save_debrief(
    self,
    scope: RecruiterScope,
    panel_id: PanelId,
    actor: ActorId,
    decision: DebriefDecision,
    reason: str,
  ) -> Debrief: ...
