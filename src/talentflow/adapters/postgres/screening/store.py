"""Postgres screening work queue with scoped leases and fenced completion."""

from dataclasses import asdict
from datetime import datetime, timedelta
from typing import cast
from uuid import uuid4

from sqlalchemy import Connection, and_, func, insert, or_, select, update

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening.tables import evaluations, jobs
from talentflow.core.screening.model import ScoringModel
from talentflow.core.screening.queue import (
  ClaimedJob,
  ExhaustedJob,
  JobOutcome,
  JobState,
  JobStatus,
  TriageReason,
)
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  TenantId,
)

LEASE_DURATION = timedelta(seconds=60)
MAX_ATTEMPTS = 3


class BoundJobQueue:
  """Enqueue on the caller's connection, so the job commits with the work that requested it."""

  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def enqueue(
    self,
    scope: RecruiterScope,
    *,
    pod: ClientPodId | None,
    tier: ConfidentialityTier,
    candidate: CandidateId,
    requester: ActorId,
    model: ScoringModel,
  ) -> JobId:
    job = JobId(f"job_{uuid4().hex}")
    self._connection.execute(
      insert(jobs).values(
        id=job.value,
        tenant_id=scope.tenant.value,
        pod_id=pod.value if pod else None,
        confidentiality_tier=tier.value,
        candidate_id=candidate.value,
        requester_id=requester.value,
        requester_pod_ids=sorted(pod_id.value for pod_id in scope.pods),
        requester_clearance=scope.clearance.value,
        status=JobState.queued,
        attempt=0,
        scoring_model=model,
      )
    )
    return job

  def scoring_model(self, job: JobId) -> ScoringModel | None:
    model = self._connection.scalar(select(jobs.c.scoring_model).where(jobs.c.id == job.value))
    return ScoringModel(model) if model is not None else None


class PostgresJobQueue:
  def __init__(self, database: Database) -> None:
    self._database = database

  def status(self, scope: RecruiterScope, job_id: JobId) -> JobStatus | None:
    with self._database.transaction(scope) as connection:
      record = connection.execute(
        select(jobs.c.status, jobs.c.attempt, jobs.c.triage_reason).where(
          jobs.c.tenant_id == scope.tenant.value, jobs.c.id == job_id.value
        )
      ).first()
    if record is None:
      return None
    reason = TriageReason(record.triage_reason) if record.triage_reason is not None else None
    return JobStatus(job_id, JobState(record.status), record.attempt, reason)

  def claim(self, poll_scope: RecruiterScope) -> ClaimedJob | ExhaustedJob | None:
    if len(poll_scope.pods) > 1:
      raise ValueError("Each worker poll must name at most one Client Pod")
    pod = next(iter(poll_scope.pods), None)
    expired = and_(
      jobs.c.status == JobState.running, jobs.c.lease_expires_at <= func.clock_timestamp()
    )
    next_in_scope = (
      select(jobs)
      .where(
        jobs.c.tenant_id == poll_scope.tenant.value,
        jobs.c.pod_id.is_not_distinct_from(pod.value if pod else None),
      )
      .order_by(jobs.c.created_at, jobs.c.id)
      .limit(1)
      .with_for_update(skip_locked=True)
    )
    with self._database.transaction(poll_scope) as connection:
      stalled = connection.execute(
        next_in_scope.where(expired, jobs.c.attempt >= MAX_ATTEMPTS)
      ).first()
      if stalled is not None:
        connection.execute(
          update(jobs)
          .where(jobs.c.tenant_id == stalled.tenant_id, jobs.c.id == stalled.id)
          .values(
            status=JobState.triage,
            triage_reason=TriageReason.attempts_exhausted,
            lease_token=None,
            lease_expires_at=None,
          )
        )
        return ExhaustedJob(
          id=JobId(stalled.id),
          candidate=CandidateId(stalled.candidate_id),
          tenant=TenantId(stalled.tenant_id),
          pod=ClientPodId(stalled.pod_id) if stalled.pod_id is not None else None,
          tier=ConfidentialityTier(stalled.confidentiality_tier),
        )

      record = connection.execute(
        next_in_scope.where(
          or_(jobs.c.status == JobState.queued, expired), jobs.c.attempt < MAX_ATTEMPTS
        )
      ).first()
      if record is None:
        return None
      token = uuid4()
      attempt = record.attempt + 1
      now = cast("datetime", connection.scalar(select(func.clock_timestamp())))
      connection.execute(
        update(jobs)
        .where(jobs.c.tenant_id == record.tenant_id, jobs.c.id == record.id)
        .values(
          status=JobState.running,
          attempt=attempt,
          lease_token=token,
          lease_expires_at=now + LEASE_DURATION,
        )
      )
      return ClaimedJob(
        id=JobId(record.id),
        candidate=CandidateId(record.candidate_id),
        requester=ActorId(record.requester_id),
        scope=RecruiterScope(
          tenant=TenantId(record.tenant_id),
          pods=frozenset(ClientPodId(pod_id) for pod_id in record.requester_pod_ids),
          clearance=ConfidentialityTier(record.requester_clearance),
        ),
        token=token,
        attempt=attempt,
        pod=ClientPodId(record.pod_id) if record.pod_id is not None else None,
        tier=ConfidentialityTier(record.confidentiality_tier),
      )

  def finish(self, claim: ClaimedJob, outcome: JobOutcome) -> bool:
    """Fence completion on the token, attempt and current database clock after locking the row."""
    where = (
      jobs.c.tenant_id == claim.scope.tenant.value,
      jobs.c.id == claim.id.value,
      jobs.c.status == JobState.running,
      jobs.c.attempt == claim.attempt,
      jobs.c.lease_token == claim.token,
    )
    with self._database.transaction(claim.scope) as connection:
      record = connection.execute(select(jobs).where(*where).with_for_update()).first()
      if record is None:
        return False
      reason = outcome if isinstance(outcome, TriageReason) else None
      update_result = connection.execute(
        update(jobs)
        .where(*where, jobs.c.lease_expires_at > func.clock_timestamp())
        .values(
          status=JobState.completed if reason is None else JobState.triage,
          triage_reason=reason,
          lease_token=None,
          lease_expires_at=None,
        )
      )
      if update_result.rowcount != 1:
        return False
      if not isinstance(outcome, TriageReason):
        connection.execute(
          insert(evaluations).values(
            tenant_id=record.tenant_id,
            job_id=record.id,
            candidate_id=record.candidate_id,
            pod_id=record.pod_id,
            confidentiality_tier=record.confidentiality_tier,
            result=asdict(outcome),
          )
        )
      return True
