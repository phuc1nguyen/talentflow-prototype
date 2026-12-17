"""The Admin's Tenant-wide queue and Retry, against Postgres."""

import pytest
from screening.test_ai_scoring_switch import ADMIN_ACTOR, SILICO_ADMIN, Submitter, Worker, state
from sqlalchemy import text
from support import ACTORS, CARBON_BANK, Postgres, seed_requisitions

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening import PostgresTenantQueue
from talentflow.adapters.postgres.tenancy.switch import PostgresAiScoringSwitch
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.queue import RETRYABLE, JobState, Retried, TriageReason
from talentflow.core.tenancy import AdminScope, ConfidentialityTier, JobId


class Admin:
  def __init__(self, database: Database) -> None:
    self.events = MemorySink()
    self.queue = PostgresTenantQueue(database, self.events)


@pytest.fixture
def admin(database: Database, postgres: Postgres) -> Admin:
  seed_requisitions(postgres)
  return Admin(database)


def triage(postgres: Postgres, job: JobId, reason: TriageReason) -> None:
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        UPDATE screening_jobs SET status = 'triage', attempt = 2, triage_reason = :reason
        WHERE id = :job
      """),
      {"job": job.value, "reason": reason.value},
    )


def test_the_admin_queue_lists_every_pod_of_its_tenant_newest_first(
  database: Database, admin: Admin
) -> None:
  submitter = Submitter(database)
  first, carbon_bank, last = (
    submitter.submit("SI_RECRUITER"),
    submitter.submit("CB_T3"),
    submitter.submit("SI_RECRUITER"),
  )

  silico = admin.queue.jobs(SILICO_ADMIN)

  assert [job.id for job in silico] == [last, first]
  assert all(
    (job.status, job.attempt, job.triage_reason, job.tier)
    == (JobState.queued, 0, None, ConfidentialityTier.restricted)
    for job in silico
  )
  assert {job.pod for job in silico} == ACTORS["SI_RECRUITER"].scope.pods
  assert [job.id for job in admin.queue.jobs(AdminScope(CARBON_BANK))] == [carbon_bank]


@pytest.mark.parametrize("reason", list(TriageReason))
def test_retry_requeues_exactly_the_retryable_reasons_and_reports_each(
  database: Database, postgres: Postgres, admin: Admin, reason: TriageReason
) -> None:
  job = Submitter(database).submit("SI_RECRUITER")
  triage(postgres, job, reason)
  worker = Worker(database)

  retried = admin.queue.retry(SILICO_ADMIN, ADMIN_ACTOR, job)

  if reason not in RETRYABLE:
    assert retried is None and not admin.events.events
    assert state(worker, "SI_RECRUITER", job) == (JobState.triage, reason)
    return
  pod = next(iter(ACTORS["SI_RECRUITER"].scope.pods))
  assert retried == Retried(job, SILICO_ADMIN.tenant, pod, ConfidentialityTier.restricted, reason)
  assert state(worker, "SI_RECRUITER", job) == (JobState.queued, None)
  (entry,) = admin.queue.jobs(SILICO_ADMIN)
  assert (entry.status, entry.attempt, entry.retryable) == (JobState.queued, 0, False)
  (event,) = admin.events.events
  assert event.event_name == "screening.job_retried"
  assert event.ui_trigger is not None and event.ui_trigger.value == "retry_job"
  assert (event.tenant_context.tenant, event.tenant_context.pod) == (
    SILICO_ADMIN.tenant.ref,
    pod.ref,
  )
  assert dict(event.properties) == {
    "job": job.ref,
    "actor": ADMIN_ACTOR.ref,
    "reason": reason,
    "confidentiality_tier": 2,
  }


def test_an_ai_disabled_job_stays_in_triage_until_ai_scoring_is_back_on(
  database: Database, postgres: Postgres, admin: Admin
) -> None:
  job = Submitter(database).submit("SI_RECRUITER")
  triage(postgres, job, TriageReason.ai_disabled)
  switch = PostgresAiScoringSwitch(database, MemorySink())
  switch.switch(SILICO_ADMIN, ADMIN_ACTOR, False)
  worker = Worker(database)

  assert admin.queue.retry(SILICO_ADMIN, ADMIN_ACTOR, job) is None
  assert not admin.events.events
  assert state(worker, "SI_RECRUITER", job) == (JobState.triage, TriageReason.ai_disabled)

  switch.switch(SILICO_ADMIN, ADMIN_ACTOR, True)
  assert admin.queue.retry(SILICO_ADMIN, ADMIN_ACTOR, job) is not None
  assert state(worker, "SI_RECRUITER", job) == (JobState.queued, None)


@pytest.mark.parametrize("reason", list(TriageReason))
def test_the_databases_retry_policy_holds_the_same_reasons_as_retryable(
  database: Database, postgres: Postgres, admin: Admin, reason: TriageReason
) -> None:
  job = Submitter(database).submit("SI_RECRUITER")
  triage(postgres, job, reason)

  with database.transaction(SILICO_ADMIN) as connection:
    requeued = connection.execute(
      text("""
        UPDATE screening_jobs SET status = 'queued', attempt = 0, triage_reason = NULL
        WHERE id = :job
      """),
      {"job": job.value},
    ).rowcount

  assert requeued == int(reason in RETRYABLE)


def test_an_admin_cannot_retry_the_other_tenants_job(
  database: Database, postgres: Postgres, admin: Admin
) -> None:
  job = Submitter(database).submit("CB_T3")
  triage(postgres, job, TriageReason.model_unavailable)

  assert admin.queue.retry(SILICO_ADMIN, ADMIN_ACTOR, job) is None
  assert not admin.events.events


def test_a_retried_job_is_scored_by_the_next_poll(
  database: Database, postgres: Postgres, admin: Admin
) -> None:
  job = Submitter(database).submit("SI_RECRUITER")
  triage(postgres, job, TriageReason.ai_disabled)
  worker = Worker(database)

  assert admin.queue.retry(SILICO_ADMIN, ADMIN_ACTOR, job) is not None
  worker.run("SI_RECRUITER")

  assert state(worker, "SI_RECRUITER", job) == (JobState.completed, None)
  assert worker.inference.calls == 1
