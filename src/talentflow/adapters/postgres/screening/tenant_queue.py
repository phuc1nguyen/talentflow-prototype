"""The Admin's view of the Tenant's screening queue, and Retry. Row-level security shows an Admin
scope every job of its Tenant and lets it requeue only a retryable triage (migration 0006). An
`ai_disabled` job stays in triage while the switch is still off, since the worker would only
triage it again."""

from sqlalchemy import select, update

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening.tables import jobs
from talentflow.adapters.postgres.tenancy.switch import ai_scoring_enabled
from talentflow.core.screening.events import job_retried
from talentflow.core.screening.queue import (
  RETRYABLE,
  JobState,
  QueueEntry,
  Retried,
  TriageReason,
)
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import (
  ActorId,
  AdminScope,
  ClientPodId,
  ConfidentialityTier,
  JobId,
)

SHOWN = 200


class PostgresTenantQueue:
  def __init__(self, database: Database, events: EventSink) -> None:
    self._database = database
    self._events = events

  def jobs(self, scope: AdminScope) -> tuple[QueueEntry, ...]:
    with self._database.transaction(scope) as connection:
      rows = connection.execute(
        select(
          jobs.c.id,
          jobs.c.status,
          jobs.c.attempt,
          jobs.c.triage_reason,
          jobs.c.pod_id,
          jobs.c.confidentiality_tier,
          jobs.c.created_at,
        )
        .where(jobs.c.tenant_id == scope.tenant.value)
        .order_by(jobs.c.created_at.desc(), jobs.c.id)
        .limit(SHOWN)
      ).all()
    return tuple(
      QueueEntry(
        id=JobId(row.id),
        status=JobState(row.status),
        attempt=row.attempt,
        triage_reason=TriageReason(row.triage_reason) if row.triage_reason else None,
        pod=ClientPodId(row.pod_id) if row.pod_id is not None else None,
        tier=ConfidentialityTier(row.confidentiality_tier),
        queued_at=row.created_at,
      )
      for row in rows
    )

  def retry(self, scope: AdminScope, actor: ActorId, job: JobId) -> Retried | None:
    where = (jobs.c.tenant_id == scope.tenant.value, jobs.c.id == job.value)
    with self._database.transaction(scope) as connection:
      row = connection.execute(
        select(jobs.c.pod_id, jobs.c.confidentiality_tier, jobs.c.triage_reason)
        .where(
          *where,
          jobs.c.status == JobState.triage,
          jobs.c.triage_reason.in_(sorted(RETRYABLE)),
        )
        .with_for_update()
      ).first()
      if row is None:
        return None
      if row.triage_reason == TriageReason.ai_disabled and not ai_scoring_enabled(
        connection, scope.tenant
      ):
        return None
      connection.execute(
        update(jobs).where(*where).values(status=JobState.queued, attempt=0, triage_reason=None)
      )
    retried = Retried(
      id=job,
      tenant=scope.tenant,
      pod=ClientPodId(row.pod_id) if row.pod_id is not None else None,
      tier=ConfidentialityTier(row.confidentiality_tier),
      reason=TriageReason(row.triage_reason),
    )
    self._events.emit(job_retried(retried, actor))
    return retried
