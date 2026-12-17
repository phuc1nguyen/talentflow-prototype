"""The Rubric, the Panel and its Scorecards, the Reveal and the Debrief, as settled in #25."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from talentflow.core.identity import GUEST_REVIEW_LINK_LIFETIME_MAX
from talentflow.core.telemetry import RefKind
from talentflow.core.tenancy import (
  ActorId,
  AssignmentId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  RequisitionId,
  SourceShortlistId,
  TypedId,
)

CRITERION_KEY = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
OPERATION_KEY = re.compile(r"[0-9a-f]{32}")
REASON_MAX = 1000
LABEL_MAX = 80


class PanelId(TypedId):
  kind = RefKind.panel


class RubricId(TypedId):
  kind = RefKind.rubric


class DebriefId(TypedId):
  kind = RefKind.debrief


@dataclass(frozen=True)
class OperationKey:
  """The New Panel form's one-time key: sending the form again creates no second Panel."""

  value: str

  def __post_init__(self) -> None:
    if not OPERATION_KEY.fullmatch(self.value):
      raise ValueError("An operation key is 32 lowercase hex characters")


@dataclass(frozen=True)
class Criterion:
  """One rated criterion. `anchors[0]` describes a rating of 1, `anchors[4]` a rating of 5."""

  key: str
  label: str
  anchors: tuple[str, str, str, str, str]

  def __post_init__(self) -> None:
    if not CRITERION_KEY.fullmatch(self.key):
      raise ValueError(f"A criterion key is snake_case, got {self.key!r}")
    if not self.label.strip() or not all(anchor.strip() for anchor in self.anchors):
      raise ValueError(f"Criterion {self.key!r} needs a label and five written anchors")


@dataclass(frozen=True)
class Rubric:
  id: RubricId
  revision: int
  requisition_id: RequisitionId
  criteria: tuple[Criterion, ...]

  def __post_init__(self) -> None:
    keys = [criterion.key for criterion in self.criteria]
    if self.revision < 1 or not keys or len(set(keys)) != len(keys):
      raise ValueError("A Rubric has a positive revision and at least one criterion, keys unique")


@dataclass(frozen=True)
class Reason:
  """A required written reason: stripped, 1 to 1000 characters."""

  text: str

  def __post_init__(self) -> None:
    object.__setattr__(self, "text", self.text.strip())
    if not 1 <= len(self.text) <= REASON_MAX:
      raise ValueError(f"A reason is 1 to {REASON_MAX} characters")


@dataclass(frozen=True)
class Rating:
  value: int
  reason: Reason

  def __post_init__(self) -> None:
    if not 1 <= self.value <= 5:
      raise ValueError(f"A rating is 1 to 5, got {self.value}")


type Ratings = tuple[tuple[str, Rating], ...]
"""One Rating per criterion key, in the Rubric's order."""


def ratings_for(rubric: Rubric, ratings: Mapping[str, Rating]) -> Ratings:
  """Order `ratings` by the Rubric; raises ValueError unless the keys are exactly its criteria."""
  keys = [criterion.key for criterion in rubric.criteria]
  if set(ratings) != set(keys):
    raise ValueError("Rate every criterion of the Rubric, and nothing else")
  return tuple((key, ratings[key]) for key in keys)


def check_new_panel(reviewer_labels: tuple[str, ...], lifetime: timedelta) -> None:
  """Raises ValueError unless there is at least one distinct label and the grants last 0-72 h."""
  labels = [label.strip() for label in reviewer_labels]
  if not labels or not all(1 <= len(label) <= LABEL_MAX for label in labels):
    raise ValueError(f"A Panel needs at least one Reviewer label of 1 to {LABEL_MAX} characters")
  if len(set(labels)) != len(labels):
    raise ValueError("Reviewer labels on one Panel are distinct")
  if not timedelta(0) < lifetime <= GUEST_REVIEW_LINK_LIFETIME_MAX:
    raise ValueError("A scorecard grant lives more than zero and at most 72 hours")


@dataclass(frozen=True)
class PanelPage:
  page_number: int
  text: str


@dataclass(frozen=True)
class PanelSource:
  """One Candidate on an approved Shortlist revision, with its guest-redacted pages."""

  requisition_id: RequisitionId
  client_pod_id: ClientPodId | None
  tier: ConfidentialityTier
  source_shortlist_id: SourceShortlistId
  revision: int
  candidate_id: CandidateId
  candidate_label: str
  pages: tuple[PanelPage, ...]


@dataclass(frozen=True)
class Scorecard:
  assignment: AssignmentId
  rubric_revision: int
  ratings: Ratings
  submitted_at: datetime


class RevealCause(StrEnum):
  all_submitted = "all_submitted"
  closed = "closed"


@dataclass(frozen=True)
class Reveal:
  at: datetime
  cause: RevealCause


@dataclass(frozen=True)
class Assignment:
  id: AssignmentId
  reviewer_label: str
  expires_at: datetime
  submitted_at: datetime | None


class Decision(StrEnum):
  hire = "hire"
  no_hire = "no_hire"


@dataclass(frozen=True)
class Debrief:
  id: DebriefId
  decision: Decision
  reason: Reason
  actor: ActorId
  recorded_at: datetime
  supersedes: DebriefId | None


def current_debrief(debriefs: tuple[Debrief, ...]) -> Debrief | None:
  """The one Debrief nothing supersedes. Every earlier one stays in the trail."""
  superseded = {debrief.supersedes for debrief in debriefs}
  return next((debrief for debrief in debriefs if debrief.id not in superseded), None)


@dataclass(frozen=True)
class Revealed:
  """What a revealed Panel shows its owner. `debriefs` is the audit trail, oldest first."""

  reveal: Reveal
  scorecards: tuple[Scorecard, ...]
  debriefs: tuple[Debrief, ...]

  @property
  def current_debrief(self) -> Debrief | None:
    return current_debrief(self.debriefs)


@dataclass(frozen=True)
class PanelView:
  """A Panel as a Recruiter sees it. `revealed` is None while the Panel is collecting, so no
  rating exists in the view before the Reveal. Once revealed it is the `Revealed` Scorecards and
  Debriefs for the Panel's owner, and only the `Reveal` for any other Recruiter."""

  id: PanelId
  requisition_id: RequisitionId
  candidate_id: CandidateId
  candidate_label: str
  client_pod_id: ClientPodId | None
  tier: ConfidentialityTier
  owner: ActorId
  rubric: Rubric
  created_at: datetime
  assignments: tuple[Assignment, ...]
  revealed: Revealed | Reveal | None

  @property
  def reveal(self) -> Reveal | None:
    return self.revealed.reveal if isinstance(self.revealed, Revealed) else self.revealed

  @property
  def did_not_submit(self) -> tuple[Assignment, ...]:
    if self.revealed is None:
      return ()
    return tuple(assignment for assignment in self.assignments if assignment.submitted_at is None)


@dataclass(frozen=True)
class CreatedPanel:
  panel: PanelId
  assignments: tuple[Assignment, ...]


@dataclass(frozen=True)
class GuestPanel:
  """What one Reviewer sees: the redacted pages, the Rubric and their own Scorecard only."""

  panel: PanelId
  reviewer_label: str
  candidate_label: str
  pages: tuple[PanelPage, ...]
  rubric: Rubric
  expires_at: datetime
  scorecard: Scorecard | None
  can_submit: bool


@dataclass(frozen=True)
class Submitted:
  """`reveal` is set only for the one submission that completed the Panel."""

  scorecard: Scorecard
  reveal: Reveal | None


class CreateFailure(StrEnum):
  no_rubric = "no_rubric"
  conflict = "conflict"


class CloseFailure(StrEnum):
  unavailable = "unavailable"
  not_owner = "not_owner"
  revealed = "revealed"


class DebriefFailure(StrEnum):
  unavailable = "unavailable"
  not_owner = "not_owner"
  not_revealed = "not_revealed"
  conflict = "conflict"


class OpenFailure(StrEnum):
  unavailable = "unavailable"
  expired = "expired"


class SubmitFailure(StrEnum):
  unavailable = "unavailable"
  expired = "expired"
  closed = "closed"
  conflict = "conflict"
