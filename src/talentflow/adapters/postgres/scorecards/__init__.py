"""Persist Panels, their scorecard grants, Scorecards and Debriefs.

Row-level security decides who reads what (migration 0005): a Reviewer reads only their own
assignment, Panel snapshot, Rubric and ratings, and a Recruiter reads ratings only once the Panel
is revealed. Only the Panel's owner gets them from `view`, closes the Panel or records its
Debrief; that check is here, against the verified actor, since no actor setting reaches Postgres.
Submit, close and Debrief take the Panel's advisory lock first, so exactly one transaction
observes the Reveal and emits its event. Each event is emitted after its transaction commits.
"""

import secrets
from datetime import datetime, timedelta
from typing import Any, Literal, TypedDict, cast

from sqlalchemy import ColumnElement, Connection, DateTime, Row, and_, func, select

from talentflow.adapters.postgres import Database
from talentflow.core.scorecards.events import (
  debrief_recorded,
  panel_created,
  panel_revealed,
  scorecard_submitted,
)
from talentflow.core.scorecards.model import (
  Assignment,
  CloseFailure,
  CreatedPanel,
  CreateFailure,
  Criterion,
  Debrief,
  DebriefFailure,
  DebriefId,
  Decision,
  GuestPanel,
  OpenFailure,
  OperationKey,
  PanelId,
  PanelPage,
  PanelSource,
  PanelView,
  Rating,
  Ratings,
  Reason,
  Reveal,
  RevealCause,
  Revealed,
  Rubric,
  RubricId,
  Scorecard,
  SubmitFailure,
  Submitted,
  check_new_panel,
  current_debrief,
  ratings_for,
)
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import (
  ActorId,
  AssignmentId,
  AssignmentScope,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  RequisitionId,
  TenantId,
)

from .tables import assignments, debriefs, panels, ratings, rubrics, submissions

type AnyRow = Row[*tuple[Any, ...]]


class _CriterionRow(TypedDict):
  key: str
  label: str
  anchors: list[str]


class _PageRow(TypedDict):
  page_number: int
  text: str


def _revealed_at() -> ColumnElement[datetime]:
  return func.app.scorecard_revealed_at(
    panels.c.tenant_id, panels.c.id, type_=DateTime(timezone=True)
  ).label("revealed_at")


def _pod(value: str | None) -> ClientPodId | None:
  return ClientPodId(value) if value is not None else None


def _reveal(closed_at: datetime | None, revealed_at: datetime | None) -> Reveal | None:
  if revealed_at is None:
    return None
  return Reveal(revealed_at, RevealCause.all_submitted if closed_at is None else RevealCause.closed)


def _lock(connection: Connection, key: str) -> None:
  connection.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


def _lock_panel(connection: Connection, tenant: TenantId, panel: PanelId) -> None:
  _lock(connection, f"scorecards.panel:{tenant.value}:{panel.value}")


def _rubric(row: AnyRow) -> Rubric:
  criteria: list[Criterion] = []
  for criterion in cast(list[_CriterionRow], row.criteria):
    one, two, three, four, five = criterion["anchors"]
    criteria.append(Criterion(criterion["key"], criterion["label"], (one, two, three, four, five)))
  return Rubric(RubricId(row.id), row.revision, RequisitionId(row.requisition_id), tuple(criteria))


def _rubric_at(connection: Connection, rubric: str, revision: int) -> Rubric:
  return _rubric(
    connection.execute(
      select(rubrics).where(rubrics.c.id == rubric, rubrics.c.revision == revision)
    ).one()
  )


def _scorecards(
  connection: Connection, rubric: Rubric, *where: ColumnElement[bool]
) -> tuple[Scorecard, ...]:
  rows = connection.execute(
    select(
      submissions.c.assignment_id,
      submissions.c.rubric_revision,
      submissions.c.submitted_at,
      ratings.c.criterion_key,
      ratings.c.rating,
      ratings.c.reason,
    )
    .join(
      ratings,
      and_(
        ratings.c.tenant_id == submissions.c.tenant_id,
        ratings.c.assignment_id == submissions.c.assignment_id,
      ),
    )
    .where(*where)
    .order_by(submissions.c.submitted_at, submissions.c.assignment_id)
  ).all()
  by_assignment: dict[str, list[AnyRow]] = {}
  for row in rows:
    by_assignment.setdefault(row.assignment_id, []).append(row)
  return tuple(
    Scorecard(
      AssignmentId(assignment),
      rated[0].rubric_revision,
      ratings_for(
        rubric, {row.criterion_key: Rating(row.rating, Reason(row.reason)) for row in rated}
      ),
      rated[0].submitted_at,
    )
    for assignment, rated in by_assignment.items()
  )


def _debriefs(connection: Connection, panel: str) -> tuple[Debrief, ...]:
  rows = connection.execute(
    select(debriefs).where(debriefs.c.panel_id == panel).order_by(debriefs.c.recorded_at)
  )
  return tuple(
    Debrief(
      DebriefId(row.id),
      Decision(row.decision),
      Reason(row.reason),
      ActorId(row.actor_id),
      row.recorded_at,
      DebriefId(row.supersedes_id) if row.supersedes_id is not None else None,
    )
    for row in rows
  )


def _assignments(connection: Connection, panel: str) -> tuple[Assignment, ...]:
  rows = connection.execute(
    select(
      assignments.c.id,
      assignments.c.reviewer_label,
      assignments.c.expires_at,
      submissions.c.submitted_at,
    )
    .outerjoin(
      submissions,
      and_(
        submissions.c.tenant_id == assignments.c.tenant_id,
        submissions.c.assignment_id == assignments.c.id,
      ),
    )
    .where(assignments.c.panel_id == panel)
    .order_by(assignments.c.reviewer_label)
  )
  return tuple(
    Assignment(AssignmentId(row.id), row.reviewer_label, row.expires_at, row.submitted_at)
    for row in rows
  )


def _view(connection: Connection, row: AnyRow, *, owner: bool) -> PanelView:
  """`owner` says the viewer owns the Panel, so a revealed one carries its Scorecards."""
  rubric = _rubric_at(connection, row.rubric_id, row.rubric_revision)
  revealed: Revealed | Reveal | None = _reveal(row.closed_at, row.revealed_at)
  if revealed is not None and owner:
    scorecards = _scorecards(connection, rubric, submissions.c.panel_id == row.id)
    revealed = Revealed(revealed, scorecards, _debriefs(connection, row.id))
  return PanelView(
    id=PanelId(row.id),
    requisition_id=RequisitionId(row.requisition_id),
    candidate_id=CandidateId(row.candidate_id),
    candidate_label=row.candidate_label,
    client_pod_id=_pod(row.client_pod_id),
    tier=ConfidentialityTier(row.confidentiality_tier),
    owner=ActorId(row.owner_actor_id),
    rubric=rubric,
    created_at=row.created_at,
    assignments=_assignments(connection, row.id),
    revealed=revealed,
  )


def _owned_panel(
  connection: Connection, scope: RecruiterScope, actor: ActorId, panel: PanelId
) -> AnyRow | Literal["unavailable", "not_owner"]:
  """The locked Panel's state once `actor` is proven its owner."""
  _lock_panel(connection, scope.tenant, panel)
  row = connection.execute(
    select(
      panels.c.owner_actor_id,
      panels.c.closed_at,
      panels.c.client_pod_id,
      panels.c.confidentiality_tier,
      panels.c.created_at,
      _revealed_at(),
    ).where(panels.c.tenant_id == scope.tenant.value, panels.c.id == panel.value)
  ).one_or_none()
  if row is None:
    return "unavailable"
  if row.owner_actor_id != actor.value:
    return "not_owner"
  return row


class PostgresPanels:
  """Implements `Panels` for Recruiters and `GuestPanels` for Reviewers."""

  def __init__(self, database: Database, events: EventSink) -> None:
    self._database = database
    self._events = events

  def rubric(self, scope: RecruiterScope, requisition_id: RequisitionId) -> Rubric | None:
    with self._database.transaction(scope) as connection:
      return _current_rubric(connection, requisition_id)

  def create(
    self,
    scope: RecruiterScope,
    owner: ActorId,
    source: PanelSource,
    reviewer_labels: tuple[str, ...],
    lifetime: timedelta,
    operation: OperationKey,
  ) -> CreatedPanel | CreateFailure:
    check_new_panel(reviewer_labels, lifetime)
    labels = tuple(label.strip() for label in reviewer_labels)
    with self._database.transaction(scope) as connection:
      _lock(connection, f"scorecards.create:{scope.tenant.value}:{owner.value}:{operation.value}")
      earlier = connection.execute(
        select(
          panels.c.id,
          panels.c.source_shortlist_id,
          panels.c.shortlist_revision,
          panels.c.candidate_id,
        ).where(
          panels.c.tenant_id == scope.tenant.value,
          panels.c.owner_actor_id == owner.value,
          panels.c.operation_key == operation.value,
        )
      ).one_or_none()
      if earlier is not None:
        created = _assignments(connection, earlier.id)
        asked = (source.source_shortlist_id.value, source.revision, source.candidate_id.value)
        stored = (earlier.source_shortlist_id, earlier.shortlist_revision, earlier.candidate_id)
        if asked != stored or {a.reviewer_label for a in created} != set(labels):
          return CreateFailure.conflict
        return CreatedPanel(PanelId(earlier.id), created)
      rubric = _current_rubric(connection, source.requisition_id)
      if rubric is None:
        return CreateFailure.no_rubric
      now = cast(datetime, connection.scalar(select(func.current_timestamp())))
      panel = PanelId(f"pan_{secrets.token_hex(16)}")
      pages: list[_PageRow] = [
        {"page_number": page.page_number, "text": page.text} for page in source.pages
      ]
      connection.execute(
        panels.insert().values(
          tenant_id=scope.tenant.value,
          id=panel.value,
          requisition_id=source.requisition_id.value,
          candidate_id=source.candidate_id.value,
          client_pod_id=source.client_pod_id.value if source.client_pod_id is not None else None,
          confidentiality_tier=int(source.tier),
          source_shortlist_id=source.source_shortlist_id.value,
          shortlist_revision=source.revision,
          candidate_label=source.candidate_label,
          pages=pages,
          rubric_id=rubric.id.value,
          rubric_revision=rubric.revision,
          owner_actor_id=owner.value,
          created_at=now,
          operation_key=operation.value,
        )
      )
      created = tuple(
        Assignment(AssignmentId(f"asg_{secrets.token_hex(16)}"), label, now + lifetime, None)
        for label in labels
      )
      connection.execute(
        assignments.insert(),
        [
          {
            "tenant_id": scope.tenant.value,
            "id": assignment.id.value,
            "panel_id": panel.value,
            "reviewer_label": assignment.reviewer_label,
            "issued_at": now,
            "expires_at": assignment.expires_at,
          }
          for assignment in created
        ],
      )
    self._events.emit(
      panel_created(
        scope.tenant,
        source.client_pod_id,
        panel,
        source.requisition_id,
        owner,
        tier=source.tier,
        assigned_count=len(created),
      )
    )
    return CreatedPanel(panel, created)

  def list(self, scope: RecruiterScope) -> tuple[PanelView, ...]:
    with self._database.transaction(scope) as connection:
      rows = connection.execute(
        select(panels, _revealed_at()).order_by(panels.c.created_at.desc(), panels.c.id)
      ).all()
      return tuple(_view(connection, row, owner=False) for row in rows)

  def view(self, scope: RecruiterScope, actor: ActorId, panel: PanelId) -> PanelView | None:
    with self._database.transaction(scope) as connection:
      row = connection.execute(
        select(panels, _revealed_at()).where(
          panels.c.tenant_id == scope.tenant.value, panels.c.id == panel.value
        )
      ).one_or_none()
      if row is None:
        return None
      return _view(connection, row, owner=row.owner_actor_id == actor.value)

  def close(self, scope: RecruiterScope, actor: ActorId, panel: PanelId) -> Reveal | CloseFailure:
    with self._database.transaction(scope) as connection:
      row = _owned_panel(connection, scope, actor, panel)
      if isinstance(row, str):
        return CloseFailure(row)
      if row.revealed_at is not None:
        return CloseFailure.revealed
      closed_at = connection.execute(
        panels.update()
        .where(panels.c.tenant_id == scope.tenant.value, panels.c.id == panel.value)
        .values(closed_at=func.current_timestamp())
        .returning(panels.c.closed_at)
      ).scalar_one()
      submitted = [a.submitted_at is not None for a in _assignments(connection, panel.value)]
    reveal = Reveal(closed_at, RevealCause.closed)
    self._events.emit(
      panel_revealed(
        scope.tenant,
        _pod(row.client_pod_id),
        panel,
        reveal,
        tier=ConfidentialityTier(row.confidentiality_tier),
        created_at=row.created_at,
        submitted_count=submitted.count(True),
        did_not_submit_count=submitted.count(False),
      )
    )
    return reveal

  def record_debrief(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    panel: PanelId,
    decision: Decision,
    reason: Reason,
    supersedes: DebriefId | None,
  ) -> Debrief | DebriefFailure:
    with self._database.transaction(scope) as connection:
      row = _owned_panel(connection, scope, actor, panel)
      if isinstance(row, str):
        return DebriefFailure(row)
      if row.revealed_at is None:
        return DebriefFailure.not_revealed
      current = current_debrief(_debriefs(connection, panel.value))
      if (current.id if current is not None else None) != supersedes:
        return DebriefFailure.conflict
      debrief = DebriefId(f"dbf_{secrets.token_hex(16)}")
      recorded_at = connection.execute(
        debriefs.insert()
        .values(
          tenant_id=scope.tenant.value,
          id=debrief.value,
          panel_id=panel.value,
          decision=decision.value,
          reason=reason.text,
          actor_id=actor.value,
          recorded_at=func.current_timestamp(),
          supersedes_id=supersedes.value if supersedes is not None else None,
        )
        .returning(debriefs.c.recorded_at)
      ).scalar_one()
    recorded = Debrief(debrief, decision, reason, actor, recorded_at, supersedes)
    tier = ConfidentialityTier(row.confidentiality_tier)
    self._events.emit(
      debrief_recorded(scope.tenant, _pod(row.client_pod_id), panel, recorded, tier)
    )
    return recorded

  def open(self, scope: AssignmentScope) -> GuestPanel | OpenFailure:
    with self._database.transaction(scope) as connection:
      row = _grant(connection, scope)
      if row is None:
        return OpenFailure.unavailable
      if not row.live:
        return OpenFailure.expired
      rubric = _rubric_at(connection, row.rubric_id, row.rubric_revision)
      own = _scorecards(connection, rubric, submissions.c.assignment_id == scope.assignment.value)
    scorecard = own[0] if own else None
    return GuestPanel(
      panel=PanelId(row.panel_id),
      reviewer_label=row.reviewer_label,
      candidate_label=row.candidate_label,
      pages=tuple(
        PanelPage(page["page_number"], page["text"]) for page in cast(list[_PageRow], row.pages)
      ),
      rubric=rubric,
      expires_at=row.expires_at,
      scorecard=scorecard,
      can_submit=scorecard is None and row.revealed_at is None,
    )

  def submit(
    self, scope: AssignmentScope, rubric_revision: int, ratings: Ratings
  ) -> Submitted | SubmitFailure:
    with self._database.transaction(scope) as connection:
      panel = connection.scalar(
        select(assignments.c.panel_id).where(
          assignments.c.tenant_id == scope.tenant.value,
          assignments.c.id == scope.assignment.value,
        )
      )
      if panel is None:
        return SubmitFailure.unavailable
      _lock_panel(connection, scope.tenant, PanelId(panel))
      row = _grant(connection, scope)
      if row is None:
        return SubmitFailure.unavailable
      if not row.live:
        return SubmitFailure.expired
      rubric = _rubric_at(connection, row.rubric_id, row.rubric_revision)
      ordered = ratings_for(rubric, dict(ratings))
      stored = _scorecards(
        connection, rubric, submissions.c.assignment_id == scope.assignment.value
      )
      if stored:
        if (stored[0].rubric_revision, stored[0].ratings) == (rubric_revision, ordered):
          return Submitted(stored[0], None)
        return SubmitFailure.conflict
      if row.revealed_at is not None:
        return SubmitFailure.closed
      if rubric_revision != rubric.revision:
        return SubmitFailure.conflict
      submitted_at = _insert_scorecard(connection, scope, panel, rubric, ordered)
      revealed_at = connection.scalar(
        select(func.app.scorecard_revealed_at(scope.tenant.value, panel))
      )
      pod, panel_id = _pod(row.client_pod_id), PanelId(panel)
      tier = ConfidentialityTier(row.confidentiality_tier)
      emitted = [
        scorecard_submitted(
          scope.tenant,
          pod,
          panel_id,
          scope.assignment,
          tier=tier,
          created_at=row.created_at,
          submitted_at=submitted_at,
        )
      ]
      reveal = _reveal(None, revealed_at)
      if reveal is not None:
        assigned = connection.scalar(
          select(func.app.scorecard_assignment_count(scope.tenant.value, panel))
        )
        emitted.append(
          panel_revealed(
            scope.tenant,
            pod,
            panel_id,
            reveal,
            tier=tier,
            created_at=row.created_at,
            submitted_count=cast(int, assigned),
            did_not_submit_count=0,
          )
        )
    for event in emitted:
      self._events.emit(event)
    scorecard = Scorecard(scope.assignment, rubric.revision, ordered, submitted_at)
    return Submitted(scorecard, reveal)


def _current_rubric(connection: Connection, requisition_id: RequisitionId) -> Rubric | None:
  row = connection.execute(
    select(rubrics)
    .where(rubrics.c.requisition_id == requisition_id.value)
    .order_by(rubrics.c.revision.desc())
    .limit(1)
  ).one_or_none()
  return _rubric(row) if row is not None else None


def _grant(connection: Connection, scope: AssignmentScope) -> AnyRow | None:
  """The Reviewer's assignment and its Panel, with the grant checked on the database clock."""
  return connection.execute(
    select(
      assignments.c.panel_id,
      assignments.c.reviewer_label,
      assignments.c.expires_at,
      (assignments.c.expires_at > func.current_timestamp()).label("live"),
      panels.c.candidate_label,
      panels.c.pages,
      panels.c.rubric_id,
      panels.c.rubric_revision,
      panels.c.client_pod_id,
      panels.c.confidentiality_tier,
      panels.c.created_at,
      _revealed_at(),
    )
    .join(
      panels,
      and_(panels.c.tenant_id == assignments.c.tenant_id, panels.c.id == assignments.c.panel_id),
    )
    .where(
      assignments.c.tenant_id == scope.tenant.value, assignments.c.id == scope.assignment.value
    )
  ).one_or_none()


def _insert_scorecard(
  connection: Connection, scope: AssignmentScope, panel: str, rubric: Rubric, ordered: Ratings
) -> datetime:
  submitted_at = connection.execute(
    submissions.insert()
    .values(
      tenant_id=scope.tenant.value,
      assignment_id=scope.assignment.value,
      panel_id=panel,
      rubric_id=rubric.id.value,
      rubric_revision=rubric.revision,
      submitted_at=func.current_timestamp(),
    )
    .returning(submissions.c.submitted_at)
  ).scalar_one()
  rows = [
    {
      "tenant_id": scope.tenant.value,
      "panel_id": panel,
      "assignment_id": scope.assignment.value,
      "criterion_key": key,
      "rating": rating.value,
      "reason": rating.reason.text,
    }
    for key, rating in ordered
  ]
  connection.execute(ratings.insert(), rows)
  return submitted_at
