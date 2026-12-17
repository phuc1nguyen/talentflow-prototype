"""The AI scoring switch, end to end against Postgres: while a Tenant's switch is off, its jobs go
to manual triage as `ai_disabled` without Redaction or a model call, and the other Tenant's jobs
are still scored."""

from datetime import UTC, datetime

import pytest
from support import ACTORS, CARBON_BANK, SILICO, Postgres, seed_requisitions

from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs, hand_off_to_screening
from talentflow.adapters.postgres.tenancy.switch import PostgresAiScoringSwitch
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload
from talentflow.core.screening.inference import EvaluationPolicy, Reply
from talentflow.core.screening.queue import JobState, Screened, TriageReason
from talentflow.core.screening.worker import ScreeningInput, infer, run_once
from talentflow.core.tenancy import ActorId, AdminScope, ConfidentialityTier, JobId, RequisitionId

SILICO_ADMIN = AdminScope(SILICO)
ADMIN_ACTOR = ActorId("act_8s3vn6q1")
REQUISITIONS = {"SI_RECRUITER": "req_2c7hn5q8", "CB_T3": "req_4d7yr5v2"}


class CountingInference:
  """The deterministic mock, counting every call the worker makes to a model."""

  def __init__(self) -> None:
    self.calls = 0

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    self.calls += 1
    return DeterministicInference().evaluate(pages, policy)


class Worker:
  """`run_once` over the real queue and inputs, with a processor that counts what it was given."""

  def __init__(self, database: Database) -> None:
    self.queue = PostgresJobQueue(database)
    self.inputs = HandedOffInputs(database)
    self.inference = CountingInference()
    self.processed: list[ScreeningInput] = []
    self.events = MemorySink()

  def process(self, data: ScreeningInput) -> Screened:
    self.processed.append(data)
    return infer(self.inference, ("SQL joins for case reconciliation",), data.policy)

  def run(self, alias: str) -> None:
    assert run_once(self.queue, self.inputs, self.process, ACTORS[alias].scope, self.events)


class Submitter:
  def __init__(self, database: Database) -> None:
    self.intake = IntakeStore(database, hand_off_to_screening(MemorySink()))
    self.count = 0

  def submit(self, alias: str) -> JobId:
    actor = ACTORS[alias]
    self.count += 1
    upload = CvUpload(
      CandidateName("Hồ", "Ngọc", ("Hà", "Hân", "Hằng")[self.count - 1]),
      "synthetic-ai-scoring.pdf",
      f"%PDF-1.7\nSynthetic AI scoring probe {self.count}\n".encode(),
      ConfidentialityTier.restricted,
      datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    job = self.intake.submit(
      actor.scope, actor.actor_id, RequisitionId(REQUISITIONS[alias]), f"{self.count:032x}", upload
    )
    assert isinstance(job, JobId)
    return job


@pytest.fixture
def worker(database: Database, postgres: Postgres) -> Worker:
  seed_requisitions(postgres)
  return Worker(database)


def state(worker: Worker, alias: str, job: JobId) -> tuple[JobState, TriageReason | None]:
  status = worker.queue.status(ACTORS[alias].scope, job)
  assert status is not None
  return status.status, status.triage_reason


def test_with_the_switch_off_a_job_is_triaged_ai_disabled_and_no_model_is_called(
  database: Database, worker: Worker
) -> None:
  switch = PostgresAiScoringSwitch(database, MemorySink())
  job = Submitter(database).submit("SI_RECRUITER")
  assert switch.switch(SILICO_ADMIN, ADMIN_ACTOR, False)

  worker.run("SI_RECRUITER")

  assert state(worker, "SI_RECRUITER", job) == (JobState.triage, TriageReason.ai_disabled)
  assert worker.processed == [] and worker.inference.calls == 0
  (event,) = worker.events.events
  assert event.event_name == "screening.job_triaged"
  assert event.properties["reason"] is TriageReason.ai_disabled
  assert event.properties["job"] == job.ref


def test_one_tenant_off_leaves_the_other_scored_and_switching_on_restores_scoring(
  database: Database, worker: Worker
) -> None:
  switch = PostgresAiScoringSwitch(database, MemorySink())
  submitter = Submitter(database)
  silico, carbon_bank = submitter.submit("SI_RECRUITER"), submitter.submit("CB_T3")
  assert switch.switch(SILICO_ADMIN, ADMIN_ACTOR, False)

  worker.run("SI_RECRUITER")
  worker.run("CB_T3")

  assert state(worker, "SI_RECRUITER", silico) == (JobState.triage, TriageReason.ai_disabled)
  assert state(worker, "CB_T3", carbon_bank) == (JobState.completed, None)
  assert worker.inference.calls == 1

  assert switch.switch(SILICO_ADMIN, ADMIN_ACTOR, True)
  again = submitter.submit("SI_RECRUITER")
  worker.run("SI_RECRUITER")

  assert state(worker, "SI_RECRUITER", again) == (JobState.completed, None)
  assert worker.inference.calls == 2


def test_the_worker_reads_the_switch_with_the_cv_for_every_job(
  database: Database, worker: Worker
) -> None:
  switch = PostgresAiScoringSwitch(database, MemorySink())
  job = Submitter(database).submit("SI_RECRUITER")
  scope = ACTORS["SI_RECRUITER"].scope
  data = worker.inputs.load(scope, job)
  assert data is not None and data.ai_scoring_enabled

  switch.switch(SILICO_ADMIN, ADMIN_ACTOR, False)
  data = worker.inputs.load(scope, job)

  assert data is not None and not data.ai_scoring_enabled
  assert PostgresAiScoringSwitch(database, MemorySink()).enabled(ACTORS["CB_T3"].scope)


def test_a_switch_emits_one_event_after_commit_and_a_repeat_emits_none(database: Database) -> None:
  events = MemorySink()
  switch = PostgresAiScoringSwitch(database, events)

  assert switch.switch(SILICO_ADMIN, ADMIN_ACTOR, False)
  assert not switch.switch(SILICO_ADMIN, ADMIN_ACTOR, False)

  (event,) = events.events
  assert event.event_name == "tenancy.ai_scoring_switched"
  assert event.ui_trigger is not None and event.ui_trigger.value == "switch_ai_scoring"
  assert event.tenant_context.tenant == SILICO.ref and event.tenant_context.pod is None
  assert dict(event.properties) == {"actor": ADMIN_ACTOR.ref, "enabled": False}
  assert not switch.enabled(SILICO_ADMIN)
  assert not switch.enabled(ACTORS["SI_RECRUITER_OTHER_POD"].scope)
  assert switch.enabled(AdminScope(CARBON_BANK))
