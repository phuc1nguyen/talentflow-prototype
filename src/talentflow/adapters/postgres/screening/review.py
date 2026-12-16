"""Read advisory evidence and persist append-only recruiter review history."""

from dataclasses import dataclass, replace
from typing import Any, NotRequired, TypedDict, cast

from sqlalchemy import Connection, Row, and_, func, insert, or_, select

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening.tables import approvals, dispositions, evaluations, jobs
from talentflow.core.screening.events import approval_decided, disposition_saved
from talentflow.core.screening.inference import Evaluation, Evidence
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import JobState, JobStatus, TriageReason
from talentflow.core.screening.review import (
  Approval,
  Decision,
  Disposition,
  JobRecord,
  JobReview,
  JobSummary,
  ReviewFailure,
  disposition_rationale,
  review_rationale,
)
from talentflow.core.telemetry import EventSink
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


class _EvaluationRecord(TypedDict):
  policy_version: str
  score: float
  band: str
  matched: list[dict[str, Any]]
  missing: list[str]
  model: str
  pages: NotRequired[list[str]]
  labels: NotRequired[dict[str, str]]


def _evaluation(result: object) -> Evaluation | None:
  if result is None:
    return None
  data = cast("_EvaluationRecord", result)
  return Evaluation(
    data["policy_version"],
    data["score"],
    Band(data["band"]),
    tuple(Evidence(**evidence) for evidence in data["matched"]),
    tuple(data["missing"]),
    data["model"],
    tuple(data.get("pages", ())),
    data.get("labels", {}),
  )


def _job_record(row: Row[*tuple[Any, ...]]) -> JobRecord:
  reason = TriageReason(row.triage_reason) if row.triage_reason is not None else None
  return JobRecord(
    JobStatus(JobId(row.id), JobState(row.status), row.attempt, reason),
    CandidateId(row.candidate_id),
    ClientPodId(row.pod_id) if row.pod_id is not None else None,
    ConfidentialityTier(row.confidentiality_tier),
    row.created_at,
  )


def _source_shortlist(job_id: JobId) -> SourceShortlistId:
  # Each job represents one candidate and one potential source Shortlist.
  return SourceShortlistId(f"ssl_{job_id.value.removeprefix('job_')}")


def _disposition(row: Row[*tuple[Any, ...]]) -> Disposition:
  return Disposition(
    row.revision, Decision(row.decision), row.rationale, ActorId(row.actor_id), row.recorded_at
  )


def _approval(job: Row[*tuple[Any, ...]], row: Row[*tuple[Any, ...]]) -> Approval:
  return Approval(
    shortlist=_source_shortlist(JobId(job.id)),
    revision=row.revision,
    tenant=TenantId(job.tenant_id),
    candidate=CandidateId(job.candidate_id),
    pod=ClientPodId(job.pod_id) if job.pod_id is not None else None,
    tier=ConfidentialityTier(job.confidentiality_tier),
    actor=ActorId(row.actor_id),
    rationale=row.rationale,
    approved_at=row.approved_at,
  )


def _current_disposition(
  connection: Connection, tenant: str, job_id: str
) -> Row[*tuple[Any, ...]] | None:
  return connection.execute(
    select(dispositions)
    .filter_by(tenant_id=tenant, job_id=job_id)
    .order_by(dispositions.c.revision.desc())
    .limit(1)
  ).one_or_none()


def _read_approval(
  connection: Connection, tenant: str, job_id: str, revision: int
) -> Row[*tuple[Any, ...]] | None:
  return connection.execute(
    select(approvals).filter_by(tenant_id=tenant, job_id=job_id, revision=revision)
  ).one_or_none()


def _lock_reviewable_job(
  connection: Connection, scope: RecruiterScope, job_id: JobId
) -> Row[*tuple[Any, ...]] | None:
  return connection.execute(
    select(jobs, evaluations.c.result)
    .join(
      evaluations,
      and_(jobs.c.tenant_id == evaluations.c.tenant_id, jobs.c.id == evaluations.c.job_id),
    )
    .where(
      jobs.c.tenant_id == scope.tenant.value,
      jobs.c.id == job_id.value,
      jobs.c.status == JobState.completed,
      jobs.c.confidentiality_tier <= scope.clearance.value,
      or_(jobs.c.pod_id.is_(None), jobs.c.pod_id.in_([pod.value for pod in scope.pods])),
    )
    .with_for_update(of=jobs, key_share=True)
  ).one_or_none()


@dataclass(frozen=True)
class Replayed:
  """An approval an earlier call committed; this call wrote nothing."""

  approval: Approval


class BoundScreeningApprovals:
  """Write approval on a caller-owned, recruiter-scoped transaction."""

  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def approve(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    job_id: JobId,
    expected_revision: int,
    rationale: str,
  ) -> Approval | Replayed | ReviewFailure:
    rationale = review_rationale(rationale)
    tenant, job = scope.tenant.value, job_id.value
    subject = _lock_reviewable_job(self._connection, scope, job_id)
    if subject is None:
      return ReviewFailure.unavailable
    current = _current_disposition(self._connection, tenant, job)
    if (
      current is None
      or current.revision != expected_revision
      or current.decision != Decision.shortlist
    ):
      return ReviewFailure.conflict
    prior = _read_approval(self._connection, tenant, job, expected_revision)
    if prior is not None:
      if prior.actor_id != actor.value or prior.rationale != rationale:
        return ReviewFailure.conflict
      return Replayed(_approval(subject, prior))
    record = self._connection.execute(
      insert(approvals)
      .values(
        tenant_id=tenant,
        job_id=job,
        revision=expected_revision,
        actor_id=actor.value,
        rationale=rationale,
      )
      .returning(approvals)
    ).one()
    return _approval(subject, record)


class PostgresScreeningReview:
  def __init__(self, database: Database, events: EventSink) -> None:
    self._database = database
    self._events = events

  def workbench(self, scope: RecruiterScope) -> tuple[JobSummary, ...]:
    with self._database.transaction(scope) as connection:
      rows = connection.execute(
        select(
          jobs,
          evaluations.c.result["band"].astext.label("band"),
          evaluations.c.result["score"].as_float().label("score"),
        )
        .outerjoin(
          evaluations,
          and_(jobs.c.tenant_id == evaluations.c.tenant_id, jobs.c.id == evaluations.c.job_id),
        )
        .where(jobs.c.tenant_id == scope.tenant.value)
        .order_by(jobs.c.created_at.desc(), jobs.c.id)
      )
      return tuple(
        JobSummary(_job_record(row), Band(row.band) if row.band is not None else None, row.score)
        for row in rows
      )

  def detail(self, scope: RecruiterScope, job_id: JobId) -> JobReview | None:
    tenant, job = scope.tenant.value, job_id.value
    with self._database.transaction(scope) as connection:
      subject = connection.execute(
        select(
          jobs,
          evaluations.c.result,
          func.app.foreign_lock_taken_at(jobs.c.candidate_id).label("foreign_lock"),
        )
        .outerjoin(
          evaluations,
          and_(jobs.c.tenant_id == evaluations.c.tenant_id, jobs.c.id == evaluations.c.job_id),
        )
        .where(jobs.c.tenant_id == tenant, jobs.c.id == job)
      ).one_or_none()
      if subject is None:
        return None
      current = (
        _current_disposition(connection, tenant, job) if subject.result is not None else None
      )
      approved = (
        _read_approval(connection, tenant, job, current.revision) if current is not None else None
      )
      evaluation = _evaluation(subject.result)
      cv_hidden = subject.foreign_lock is not None
      if cv_hidden and evaluation is not None:
        evaluation = replace(
          evaluation,
          pages=(),
          matched=tuple(Evidence(cited.criterion, cited.page, "") for cited in evaluation.matched),
        )
      return JobReview(
        _job_record(subject),
        evaluation,
        _source_shortlist(job_id),
        _disposition(current) if current is not None else None,
        _approval(subject, approved) if approved is not None else None,
        cv_hidden,
      )

  def save_disposition(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    job_id: JobId,
    expected_revision: int,
    decision: Decision,
    rationale: str,
  ) -> Disposition | ReviewFailure:
    rationale = review_rationale(rationale)
    tenant, job = scope.tenant.value, job_id.value
    with self._database.transaction(scope) as connection:
      subject = _lock_reviewable_job(connection, scope, job_id)
      if subject is None:
        return ReviewFailure.unavailable
      rationale = disposition_rationale(rationale, Band(subject.result["band"]))
      current = _current_disposition(connection, tenant, job)
      revision = 0 if current is None else current.revision
      if revision != expected_revision:
        return ReviewFailure.conflict
      record = connection.execute(
        insert(dispositions)
        .values(
          tenant_id=tenant,
          job_id=job,
          revision=revision + 1,
          decision=decision,
          actor_id=actor.value,
          rationale=rationale,
        )
        .returning(dispositions)
      ).one()
    saved = _disposition(record)
    pod = ClientPodId(subject.pod_id) if subject.pod_id is not None else None
    tier = ConfidentialityTier(subject.confidentiality_tier)
    self._events.emit(disposition_saved(scope.tenant, pod, job_id, tier, saved))
    return saved

  def approve(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    job_id: JobId,
    expected_revision: int,
    rationale: str,
  ) -> Approval | ReviewFailure:
    with self._database.transaction(scope) as connection:
      outcome = BoundScreeningApprovals(connection).approve(
        scope, actor, job_id, expected_revision, rationale
      )
    if isinstance(outcome, Replayed):
      return outcome.approval
    self._events.emit(approval_decided(scope, actor, job_id, outcome))
    return outcome
