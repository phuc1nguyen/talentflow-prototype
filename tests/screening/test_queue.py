"""The worker and queue port use the real Postgres app login and admitted Requisition fixtures."""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Barrier, Event
from typing import Any

import pytest
from psycopg.errors import ForeignKeyViolation, InsufficientPrivilege
from sqlalchemy import Connection, text
from sqlalchemy.exc import DatabaseError, IntegrityError
from support import CARBON_BANK, Postgres, recruiter, seed_requisitions

from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs, hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload
from talentflow.core.screening.queue import (
  ClaimedJob,
  ExhaustedJob,
  JobState,
  Screened,
  TriageReason,
  job_outcome,
)
from talentflow.core.screening.worker import ScreeningInput, infer, run_once
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  RequisitionId,
  ReviewerActorScope,
  Scope,
  ShortlistId,
  ShortlistScope,
)

POD = ClientPodId("pod_7p2m")
OTHER_POD = ClientPodId("pod_8v6n")
SCOPE = recruiter(POD, clearance=ConfidentialityTier.restricted)
REQUESTER = ActorId("act_2c7hn5q8")
REQ = RequisitionId("req_2c7hn5q8")
PDF = b"%PDF-1.7\nSynthetic screening worker probe\n"
CONSENT = datetime(2026, 12, 1, 9, tzinfo=UTC)


@pytest.fixture
def queued(database: Database, postgres: Postgres) -> tuple[PostgresJobQueue, IntakeStore, JobId]:
  seed_requisitions(postgres)
  queue = PostgresJobQueue(database)
  intake = IntakeStore(database, hand_off_to_screening(MemorySink()))
  return queue, intake, submit(intake, 1)


def submit(
  intake: IntakeStore,
  sequence: int,
  *,
  scope: RecruiterScope = SCOPE,
  tier: ConfidentialityTier = ConfidentialityTier.restricted,
  req: RequisitionId = REQ,
  actor: ActorId = REQUESTER,
) -> JobId:
  upload = CvUpload(
    CandidateName("Nguyễn", "Văn", "Minh"),
    "fixture-s04-worker.pdf",
    PDF,
    tier,
    CONSENT,
  )
  result = intake.submit(scope, actor, req, f"{sequence:032x}", upload)
  assert isinstance(result, JobId)
  return result


def mock_processor(data: ScreeningInput) -> Screened:
  assert data.pdf == PDF
  assert data.name.family_accent_free == "Nguyen"
  assert data.policy.ref == "bp02-criteria-v1"
  return infer(DeterministicInference(), ("SQL joins for case reconciliation",), data.policy)


def evaluation_counts(database: Database, job_id: JobId) -> list[int]:
  scopes = (
    SCOPE,
    recruiter(OTHER_POD),
    recruiter(tenant=CARBON_BANK),
    recruiter(POD, clearance=ConfidentialityTier.standard),
  )
  counts: list[int] = []
  for scope in scopes:
    with database.transaction(scope) as connection:
      counts.append(
        connection.execute(
          text("SELECT count(*) FROM screening_evaluations WHERE job_id = :id"),
          {"id": job_id.value},
        ).scalar_one()
      )
  return counts


def expire_lease(postgres: Postgres, job_id: JobId) -> None:
  """Simulate a crashed worker without any wait or artificial application clock."""
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
        UPDATE screening_jobs SET lease_expires_at = clock_timestamp() - interval '1 second'
        WHERE id = :id
      """),
      {"id": job_id.value},
    )


def claim(queue: PostgresJobQueue) -> ClaimedJob:
  claimed = queue.claim(SCOPE)
  assert isinstance(claimed, ClaimedJob)
  return claimed


def test_a_scoped_worker_loads_the_committed_input_off_request_and_finishes_once(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId], database: Database
) -> None:
  queue, intake, job_id = queued
  status = queue.status(SCOPE, job_id)
  assert status is not None
  assert (status.status, status.attempt) == (JobState.queued, 0)
  assert evaluation_counts(database, job_id) == [0, 0, 0, 0]

  for denied in (
    recruiter(OTHER_POD),
    recruiter(tenant=CARBON_BANK),
    recruiter(),
    recruiter(POD, clearance=ConfidentialityTier.standard),
  ):
    assert queue.status(denied, job_id) is None
    assert not run_once(queue, HandedOffInputs(intake), mock_processor, denied, MemorySink())

  assert run_once(queue, HandedOffInputs(intake), mock_processor, SCOPE, MemorySink())
  status = queue.status(SCOPE, job_id)
  assert status is not None
  assert (status.status, status.attempt) == (JobState.completed, 1)
  assert not run_once(queue, HandedOffInputs(intake), mock_processor, SCOPE, MemorySink())
  assert evaluation_counts(database, job_id) == [1, 0, 0, 0]


def test_two_concurrent_workers_cannot_both_claim_one_job(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
) -> None:
  queue, _, job_id = queued
  barrier = Barrier(2)

  def start() -> ClaimedJob | ExhaustedJob | None:
    barrier.wait(timeout=5)
    return queue.claim(SCOPE)

  with ThreadPoolExecutor(max_workers=2) as executor:
    first = executor.submit(start)
    second = executor.submit(start)
    claims = [claim for future in (first, second) if (claim := future.result(timeout=5))]
  assert [claim.id for claim in claims] == [job_id]


def test_two_workers_claim_different_jobs_without_waiting_on_each_other(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
  postgres: Postgres,
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  queue, intake, first_id = queued
  second_id = submit(intake, 2)
  first_claimed, release_first = Event(), Event()
  holder = Database(postgres.app_url)
  open_transaction = holder.transaction

  @contextmanager
  def held_open(scope: Scope, **options: Any) -> Generator[Connection]:
    with open_transaction(scope, **options) as connection:
      yield connection
      first_claimed.set()
      assert release_first.wait(timeout=10)

  monkeypatch.setattr(holder, "transaction", held_open)
  try:
    with ThreadPoolExecutor(max_workers=2) as executor:
      first = executor.submit(PostgresJobQueue(holder).claim, SCOPE)
      assert first_claimed.wait(timeout=5)
      try:
        second = executor.submit(queue.claim, SCOPE).result(timeout=5)
      finally:
        release_first.set()
      first_claim = first.result(timeout=5)
  finally:
    holder.dispose()
  assert first_claim is not None and second is not None
  assert {first_claim.id, second.id} == {first_id, second_id}


def test_worker_skips_locked_job_and_claims_next_row(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId], database: Database
) -> None:
  queue, intake, first_id = queued
  second_id = submit(intake, 2)
  with database.transaction(SCOPE) as owner_of_first_lock:
    owner_of_first_lock.execute(
      text("SELECT id FROM screening_jobs WHERE id = :id FOR UPDATE"),
      {"id": first_id.value},
    ).scalar_one()
    with ThreadPoolExecutor(max_workers=1) as executor:
      next_claim = executor.submit(queue.claim, SCOPE).result(timeout=5)
    assert next_claim is not None
    assert next_claim.id == second_id


def test_expired_lease_is_fenced_and_retry_can_finish(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
  postgres: Postgres,
  database: Database,
) -> None:
  queue, intake, job_id = queued
  first = claim(queue)
  data = HandedOffInputs(intake).load(first.scope, first.id)
  assert data is not None
  result = job_outcome(mock_processor(data))

  expire_lease(postgres, job_id)
  assert not queue.finish(first, result)
  assert evaluation_counts(database, job_id) == [0, 0, 0, 0]

  replacement = claim(queue)
  assert replacement.id == job_id
  assert replacement.token != first.token
  assert replacement.attempt == 2
  assert not queue.finish(first, result)
  assert queue.finish(replacement, result)
  assert not queue.finish(replacement, result)
  assert evaluation_counts(database, job_id) == [1, 0, 0, 0]


def test_final_abandoned_attempt_moves_to_triage_without_evaluation(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
  postgres: Postgres,
  database: Database,
) -> None:
  queue, _, job_id = queued
  for attempt in (1, 2, 3):
    leased = claim(queue)
    assert leased.id == job_id
    assert leased.attempt == attempt
    expire_lease(postgres, job_id)

  exhausted = queue.claim(SCOPE)
  assert isinstance(exhausted, ExhaustedJob) and exhausted.id == job_id
  assert queue.claim(SCOPE) is None
  status = queue.status(SCOPE, job_id)
  assert status is not None
  assert (status.status, status.attempt, status.triage_reason) == (
    JobState.triage,
    3,
    TriageReason.attempts_exhausted,
  )
  assert evaluation_counts(database, job_id) == [0, 0, 0, 0]


@pytest.mark.parametrize("reason", list(TriageReason))
def test_processing_refusal_goes_to_actionable_triage_without_evaluation(
  reason: TriageReason, queued: tuple[PostgresJobQueue, IntakeStore, JobId], database: Database
) -> None:
  queue, intake, job_id = queued
  assert run_once(queue, HandedOffInputs(intake), lambda _input: reason, SCOPE, MemorySink())
  status = queue.status(SCOPE, job_id)
  assert status is not None
  assert (status.status, status.triage_reason) == (JobState.triage, reason)
  assert evaluation_counts(database, job_id) == [0, 0, 0, 0]


def test_app_login_cannot_overwrite_captured_worker_scope(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId], database: Database
) -> None:
  _, _, job_id = queued
  with (
    pytest.raises(DatabaseError, match="permission denied"),
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(
      text("UPDATE screening_jobs SET requester_clearance = 3 WHERE id = :id"),
      {"id": job_id.value},
    )


def test_lease_preserves_requester_context_instead_of_adopting_the_poll_scope(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
) -> None:
  queue, intake, _ = queued
  requester_scope = recruiter(POD, OTHER_POD)
  job_id = submit(intake, 2, scope=requester_scope)

  claimed = (claim(queue), claim(queue))
  scoped_lease = next(lease for lease in claimed if lease.id == job_id)

  assert scoped_lease.id == job_id
  assert scoped_lease.scope == requester_scope
  assert scoped_lease.requester == REQUESTER


def test_integrated_poll_requires_the_same_tenant_and_confidentiality_tier(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
) -> None:
  queue, intake, earlier_silico = queued
  tier3 = recruiter(tenant=CARBON_BANK)
  tier2 = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.restricted)
  job_id = submit(
    intake,
    3,
    scope=tier3,
    tier=ConfidentialityTier.exec_band_l9,
    req=RequisitionId("req_4d7yr5v2"),
    actor=ActorId("act_4d7yr5v2"),
  )

  assert queue.status(tier2, job_id) is None
  assert queue.status(SCOPE, job_id) is None
  assert queue.status(tier3, earlier_silico) is None
  assert not run_once(queue, HandedOffInputs(intake), mock_processor, tier2, MemorySink())
  assert run_once(queue, HandedOffInputs(intake), mock_processor, tier3, MemorySink())
  status = queue.status(tier3, job_id)
  assert status is not None
  assert status.status == JobState.completed
  assert queue.status(tier2, job_id) is None


@pytest.mark.parametrize(
  "overrides",
  [
    pytest.param({"requested_pods": []}, id="changed-requester-pods"),
    pytest.param({"requested_clearance": 3}, id="changed-requester-clearance"),
    pytest.param({"status": "completed", "attempt": 1}, id="job-starts-completed"),
  ],
)
def test_job_insert_requires_queued_state_and_captured_requester_scope(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
  database: Database,
  overrides: dict[str, object],
) -> None:
  queue, _, job_id = queued
  assert queue.status(SCOPE, job_id) is not None
  params = {
    "job": job_id.value,
    "requested_pods": [POD.value],
    "requested_clearance": ConfidentialityTier.restricted.value,
    "status": JobState.queued.value,
    "attempt": 0,
    "requester": REQUESTER.value,
  }
  with (
    pytest.raises(
      DatabaseError, match='row-level security policy for table "screening_jobs"'
    ) as denied,
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(
      text("""
        INSERT INTO screening_jobs (
          tenant_id, id, pod_id, confidentiality_tier, candidate_id,
          requester_id, requester_pod_ids, requester_clearance, status, attempt
        )
        SELECT tenant_id, 'job_scope_probe', pod_id, confidentiality_tier, candidate_id,
          :requester, CAST(:requested_pods AS text[]), :requested_clearance, :status, :attempt
        FROM screening_jobs WHERE id = :job
      """),
      params | overrides,
    )
  assert isinstance(denied.value.orig, InsufficientPrivilege)
  assert queue.status(SCOPE, JobId("job_scope_probe")) is None


def test_a_job_commits_only_with_the_upload_that_requested_it(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId], database: Database
) -> None:
  queue, _, job_id = queued
  with (
    pytest.raises(IntegrityError, match="violates foreign key constraint") as denied,
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(
      text("""
        INSERT INTO screening_jobs (
          tenant_id, id, pod_id, confidentiality_tier, candidate_id,
          requester_id, requester_pod_ids, requester_clearance, status, attempt
        )
        SELECT tenant_id, 'job_without_upload', pod_id, confidentiality_tier, candidate_id,
          requester_id, requester_pod_ids, requester_clearance, 'queued', 0
        FROM screening_jobs WHERE id = :job
      """),
      {"job": job_id.value},
    )
  assert isinstance(denied.value.orig, ForeignKeyViolation)
  assert queue.status(SCOPE, JobId("job_without_upload")) is None


@pytest.mark.parametrize("initial", [JobState.queued, JobState.triage])
def test_evaluation_insert_requires_a_completed_job(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId],
  database: Database,
  initial: JobState,
) -> None:
  queue, intake, job_id = queued
  if initial is JobState.triage:
    assert run_once(
      queue,
      HandedOffInputs(intake),
      lambda _input: TriageReason.unreadable_pdf,
      SCOPE,
      MemorySink(),
    )
  status = queue.status(SCOPE, job_id)
  assert status is not None and status.status is initial
  with (
    pytest.raises(
      DatabaseError, match='row-level security policy for table "screening_evaluations"'
    ) as denied,
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(
      text("""
        INSERT INTO screening_evaluations (
          tenant_id, job_id, pod_id, confidentiality_tier, candidate_id, result
        )
        SELECT tenant_id, id, pod_id, confidentiality_tier, candidate_id, '{}'::jsonb
        FROM screening_jobs WHERE id = :job
      """),
      {"job": job_id.value},
    )
  assert isinstance(denied.value.orig, InsufficientPrivilege)
  assert evaluation_counts(database, job_id) == [0, 0, 0, 0]


def test_same_tenant_shortlist_and_reviewer_scopes_see_no_stage04_relations(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId], database: Database
) -> None:
  queue, intake, _ = queued
  allowed = recruiter(tenant=CARBON_BANK)
  job_id = submit(
    intake,
    2,
    scope=allowed,
    tier=ConfidentialityTier.exec_band_l9,
    req=RequisitionId("req_4d7yr5v2"),
    actor=ActorId("act_4d7yr5v2"),
  )
  assert run_once(queue, HandedOffInputs(intake), mock_processor, allowed, MemorySink())
  status = queue.status(allowed, job_id)
  assert status is not None and status.status is JobState.completed
  counts = text("""
    SELECT (SELECT count(*) FROM intake_requisitions),
      (SELECT count(*) FROM intake_cv_uploads), (SELECT count(*) FROM intake_candidates),
      (SELECT count(*) FROM intake_candidate_details),
      (SELECT count(*) FROM intake_candidate_directory),
      (SELECT count(*) FROM screening_jobs), (SELECT count(*) FROM screening_evaluations)
  """)
  with database.transaction(allowed) as connection:
    assert tuple(connection.execute(counts).one()) == (1, 1, 1, 1, 1, 1, 1)
  for denied in (
    ShortlistScope(CARBON_BANK, ShortlistId("shl_scope_control")),
    ReviewerActorScope(CARBON_BANK, ActorId("act_3r8xn2q6")),
  ):
    with database.transaction(denied) as connection:
      assert tuple(connection.execute(counts).one()) == (0, 0, 0, 0, 0, 0, 0), denied
