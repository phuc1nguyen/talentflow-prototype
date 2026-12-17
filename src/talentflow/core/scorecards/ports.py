"""What Scorecards needs from the edges, in its own types.

A Recruiter's calls take a `RecruiterScope`; a Reviewer's take the `AssignmentScope` of their one
scorecard grant, so passing the wrong Scope is a type error. Row-level security enforces both.
"""

from datetime import timedelta
from typing import Protocol

from talentflow.core.tenancy import (
  ActorId,
  AssignmentScope,
  CandidateId,
  RecruiterScope,
  RequisitionId,
  SourceShortlistId,
)

from .model import (
  CloseFailure,
  CreatedPanel,
  CreateFailure,
  Debrief,
  DebriefFailure,
  DebriefId,
  Decision,
  GuestPanel,
  OpenFailure,
  OperationKey,
  PanelId,
  PanelSource,
  PanelView,
  Ratings,
  Reason,
  Reveal,
  Rubric,
  SubmitFailure,
  Submitted,
)


class PanelSources(Protocol):
  """Candidates on approved Shortlist revisions, with guest-redacted pages only."""

  def candidates(self, scope: RecruiterScope) -> tuple[PanelSource, ...]:
    """Every Candidate on an active approved revision within the Recruiter's reach."""
    ...

  def get(
    self,
    scope: RecruiterScope,
    source_shortlist_id: SourceShortlistId,
    revision: int,
    candidate_id: CandidateId,
  ) -> PanelSource | None:
    """One Candidate on one exact eligible revision. Absent, denied and withdrawn return None."""
    ...


class Panels(Protocol):
  """The Recruiter side. Only the Panel's owner closes it or records its Debrief."""

  def rubric(self, scope: RecruiterScope, requisition_id: RequisitionId) -> Rubric | None:
    """The Requisition's current Rubric revision."""
    ...

  def create(
    self,
    scope: RecruiterScope,
    owner: ActorId,
    source: PanelSource,
    reviewer_labels: tuple[str, ...],
    lifetime: timedelta,
    operation: OperationKey,
  ) -> CreatedPanel | CreateFailure:
    """Snapshot `source` and the current Rubric into a new Panel with one scorecard grant per
    label, each expiring `lifetime` (at most 72 h) after creation. The owner's second call with
    the same `operation` returns the first Panel, or `conflict` when it asks for another one.
    Raises ValueError for no labels, repeated labels or a lifetime outside (0, 72 h]."""
    ...

  def list(self, scope: RecruiterScope) -> tuple[PanelView, ...]:
    """Every Panel in reach, newest first. A revealed one carries only its `Reveal`."""
    ...

  def view(self, scope: RecruiterScope, actor: ActorId, panel: PanelId) -> PanelView | None:
    """Ratings appear only once the Panel is revealed, and only when `actor` owns it."""
    ...

  def close(self, scope: RecruiterScope, actor: ActorId, panel: PanelId) -> Reveal | CloseFailure:
    """Reveal early. Only the call that reveals gets a Reveal; a revealed Panel is `revealed`."""
    ...

  def record_debrief(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    panel: PanelId,
    decision: Decision,
    reason: Reason,
    supersedes: DebriefId | None,
  ) -> Debrief | DebriefFailure:
    """Append a Debrief after the Reveal. `supersedes` names the current Debrief, or None for
    the first; anything else is a `conflict`, so a stale form never overwrites a newer one."""
    ...


class GuestPanels(Protocol):
  """The Reviewer side: one scorecard grant, checked against the database clock on each call."""

  def open(self, scope: AssignmentScope) -> GuestPanel | OpenFailure: ...

  def submit(
    self, scope: AssignmentScope, rubric_revision: int, ratings: Ratings
  ) -> Submitted | SubmitFailure:
    """Store the Scorecard once. An exact retry returns the stored one with no Reveal; a changed
    one, or a stale Rubric revision, is a `conflict`. Raises ValueError when `ratings` does not
    cover the Panel's Rubric exactly (build it with `ratings_for`)."""
    ...
