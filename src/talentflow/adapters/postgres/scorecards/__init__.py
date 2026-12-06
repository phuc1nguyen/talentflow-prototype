"""Postgres storage for panel review under the caller's transaction scope."""

from uuid import uuid4

from sqlalchemy import Connection, RowMapping, text

from talentflow.adapters.postgres import Database
from talentflow.core.scorecards import (
  Criterion,
  Debrief,
  DebriefDecision,
  InterviewId,
  PanelId,
  PanelReview,
  ReviewConflict,
  ReviewUnavailable,
  RubricAnswer,
  RubricId,
  RubricResponses,
  ScorecardId,
  Submission,
  clean_reason,
)
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  RecruiterScope,
  RequisitionId,
  ReviewerActorScope,
)

REVIEW = text("""
  SELECT p.id AS panel_id, p.requisition_id, p.candidate_id, p.interview_id, p.completed_at,
         p.candidate_label, p.dossier, p.rubric_id, p.rubric_revision, p.criteria,
         p.submitted_count, p.required_count, p.revealed_at,
         s.id AS submission_id, s.actor_id AS reviewer, s.evidence_rating, s.evidence_reason,
         s.risk_rating, s.risk_reason, s.submitted_at,
         d.actor_id AS debrief_actor, d.decision, d.reason, d.recorded_at
  FROM scorecard_panels AS p
  LEFT JOIN scorecard_submissions AS s ON (s.tenant_id, s.panel_id) = (p.tenant_id, p.id)
  LEFT JOIN scorecard_debriefs AS d ON (d.tenant_id, d.panel_id) = (p.tenant_id, p.id)
  WHERE p.tenant_id = :tenant AND p.id = :panel
  ORDER BY s.submitted_at, s.id
""")
PANEL_KEY = text("""
  SELECT candidate_id, rubric_id, rubric_revision, debrief_actor_id, revealed_at
  FROM scorecard_panels WHERE tenant_id = :tenant AND id = :panel
""")
SUBMIT = text("""
  INSERT INTO scorecard_submissions (
    tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id,
    id, evidence_rating, evidence_reason, risk_rating, risk_reason
  ) VALUES (
    :tenant, :panel, :candidate, :rubric, :revision, :actor,
    :id, :evidence_rating, :evidence_reason, :risk_rating, :risk_reason
  )
  ON CONFLICT (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id) DO NOTHING
""")
OWN_SUBMISSION = text("""
  SELECT id AS submission_id, actor_id AS reviewer, evidence_rating, evidence_reason,
         risk_rating, risk_reason, submitted_at
  FROM scorecard_submissions
  WHERE tenant_id = :tenant AND panel_id = :panel AND candidate_id = :candidate
    AND rubric_id = :rubric AND rubric_revision = :revision AND actor_id = :actor
""")
SAVE_DEBRIEF = text("""
  INSERT INTO scorecard_debriefs (tenant_id, panel_id, actor_id, decision, reason)
  VALUES (:tenant, :panel, :actor, :decision, :reason)
  ON CONFLICT (tenant_id, panel_id) DO NOTHING
""")
READ_DEBRIEF = text("""
  SELECT actor_id AS debrief_actor, decision, reason, recorded_at
  FROM scorecard_debriefs WHERE tenant_id = :tenant AND panel_id = :panel
""")


def _panel_key(connection: Connection, tenant: str, panel: str) -> RowMapping:
  row = connection.execute(PANEL_KEY, {"tenant": tenant, "panel": panel}).mappings().one_or_none()
  if row is None:
    raise ReviewUnavailable
  return row


def _submission(row: RowMapping) -> Submission:
  return Submission(
    ScorecardId(row["submission_id"]),
    ActorId(row["reviewer"]),
    RubricResponses(
      RubricAnswer(row["evidence_rating"], row["evidence_reason"]),
      RubricAnswer(row["risk_rating"], row["risk_reason"]),
    ),
    row["submitted_at"],
  )


def _debrief(row: RowMapping) -> Debrief:
  return Debrief(
    ActorId(row["debrief_actor"]),
    DebriefDecision(row["decision"]),
    row["reason"],
    row["recorded_at"],
  )


class PostgresScorecards:
  def __init__(self, database: Database) -> None:
    self._database = database

  def review(
    self,
    scope: RecruiterScope | ReviewerActorScope,
    panel_id: PanelId,
    *,
    recruiter_actor: ActorId | None = None,
  ) -> PanelReview:
    # Panel progress and RLS-visible answers are read at a single statement snapshot.
    with self._database.transaction(scope, debrief_actor=recruiter_actor) as connection:
      rows = (
        connection.execute(REVIEW, {"tenant": scope.tenant.value, "panel": panel_id.value})
        .mappings()
        .all()
      )
    if not rows:
      raise ReviewUnavailable
    panel = rows[0]
    return PanelReview(
      panel_id,
      RequisitionId(panel["requisition_id"]),
      CandidateId(panel["candidate_id"]),
      InterviewId(panel["interview_id"]),
      panel["completed_at"],
      panel["candidate_label"],
      panel["dossier"],
      RubricId(panel["rubric_id"]),
      panel["rubric_revision"],
      tuple(
        Criterion(
          criterion["key"],
          criterion["label"],
          (criterion["anchors"]["1"], criterion["anchors"]["3"], criterion["anchors"]["5"]),
        )
        for criterion in panel["criteria"]
      ),
      panel["submitted_count"],
      panel["required_count"],
      panel["revealed_at"],
      tuple(_submission(row) for row in rows if row["submission_id"] is not None),
      _debrief(panel) if panel["debrief_actor"] is not None else None,
    )

  def submit(
    self, scope: ReviewerActorScope, panel_id: PanelId, revision: int, responses: RubricResponses
  ) -> Submission:
    tenant, panel = scope.tenant.value, panel_id.value
    with self._database.transaction(scope) as connection:
      key = _panel_key(connection, tenant, panel)
      if key["rubric_revision"] != revision:
        raise ReviewConflict
      assignment = {
        "tenant": tenant,
        "panel": panel,
        "candidate": key["candidate_id"],
        "rubric": key["rubric_id"],
        "revision": revision,
        "actor": scope.actor.value,
      }
      connection.execute(
        SUBMIT,
        {
          **assignment,
          "id": f"scd_{uuid4().hex}",
          "evidence_rating": responses.evidence.rating,
          "evidence_reason": responses.evidence.reason,
          "risk_rating": responses.risk.rating,
          "risk_reason": responses.risk.reason,
        },
      )
      saved = _submission(connection.execute(OWN_SUBMISSION, assignment).mappings().one())
      if saved.responses != responses:
        raise ReviewConflict
      return saved

  def save_debrief(
    self,
    scope: RecruiterScope,
    panel_id: PanelId,
    actor: ActorId,
    decision: DebriefDecision,
    reason: str,
  ) -> Debrief:
    tenant, panel = scope.tenant.value, panel_id.value
    with self._database.transaction(scope, debrief_actor=actor) as connection:
      key = _panel_key(connection, tenant, panel)
      if key["debrief_actor_id"] != actor.value or key["revealed_at"] is None:
        raise ReviewUnavailable
      reason = clean_reason(reason)
      identity = {"tenant": tenant, "panel": panel}
      connection.execute(
        SAVE_DEBRIEF,
        {**identity, "actor": actor.value, "decision": decision.value, "reason": reason},
      )
      saved = _debrief(connection.execute(READ_DEBRIEF, identity).mappings().one())
      if saved.decision != decision or saved.reason != reason:
        raise ReviewConflict
      return saved
