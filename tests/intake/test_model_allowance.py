"""The real-model allowance holds under concurrent uploads, and the app reaches it only through
its two functions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from support import REFERENCE_POD, Postgres, recruiter, seed_requisitions

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening_handoff import hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload, ModelChoice, RealModelRequest
from talentflow.core.tenancy import ActorId, ConfidentialityTier, JobId, RequisitionId

ACTOR = ActorId("act_2c7hn5q8")
SHARE = RequisitionId("req_2c7hn5q8")
SCOPE = recruiter(REFERENCE_POD, clearance=ConfidentialityTier.restricted)
UPLOAD = CvUpload(
  CandidateName("Trần", "Thị", "Hoa"),
  "fixture-candidate.pdf",
  b"%PDF-1.7\nSynthetic allowance probe\n",
  ConfidentialityTier.standard,
  datetime(2026, 12, 1, 9, tzinfo=UTC),
)
RUNS = 8


def visitor(number: int) -> str:
  return f"{number:064x}"


@pytest.fixture
def intake(database: Database, postgres: Postgres) -> IntakeStore:
  seed_requisitions(postgres)
  return IntakeStore(database, hand_off_to_screening(MemorySink()))


def concurrent_models(intake: IntakeStore, requests: list[RealModelRequest]) -> list[ModelChoice]:
  def submit(index: int) -> JobId:
    job = intake.submit(SCOPE, ACTOR, SHARE, f"{index:032x}", UPLOAD, requests[index])
    assert isinstance(job, JobId)
    return job

  with ThreadPoolExecutor(max_workers=RUNS) as pool:
    jobs = list(pool.map(submit, range(len(requests))))
  return [model for job in jobs if (model := intake.scoring_model(SCOPE, job)) is not None]


def test_concurrent_uploads_of_one_visitor_never_pass_the_visitor_cap(intake: IntakeStore) -> None:
  requests = [RealModelRequest(visitor(1), per_visitor=3, total=100)] * RUNS

  models = concurrent_models(intake, requests)

  assert sorted(models) == [ModelChoice.mock] * (RUNS - 3) + [ModelChoice.real] * 3
  assert intake.real_model_runs_left(SCOPE, requests[0]) == 0


def test_concurrent_uploads_of_many_visitors_never_pass_the_total_cap(
  intake: IntakeStore,
) -> None:
  requests = [RealModelRequest(visitor(number), per_visitor=5, total=3) for number in range(RUNS)]

  models = concurrent_models(intake, requests)

  assert models.count(ModelChoice.real) == 3
  assert intake.real_model_runs_left(SCOPE, RealModelRequest(visitor(99), 5, 3)) == 0


def test_a_new_day_forgets_the_last_days_visitors(intake: IntakeStore, postgres: Postgres) -> None:
  yesterday = datetime.now(UTC).date() - timedelta(days=1)
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("INSERT INTO intake_model_allowance VALUES (:day, :visitor, 5)"),
      {"day": yesterday, "visitor": visitor(1)},
    )
  request = RealModelRequest(visitor(1), per_visitor=5, total=5)
  assert intake.real_model_runs_left(SCOPE, request) == 5

  job = intake.submit(SCOPE, ACTOR, SHARE, f"{1:032x}", UPLOAD, request)

  assert isinstance(job, JobId) and intake.scoring_model(SCOPE, job) is ModelChoice.real
  with postgres.bypassing_rls() as superuser:
    days: list[date] = list(
      superuser.execute(text("SELECT day FROM intake_model_allowance")).scalars()
    )
  assert days == [datetime.now(UTC).date()]


@pytest.mark.parametrize(
  "statement",
  [
    "SELECT * FROM intake_model_allowance",
    "INSERT INTO intake_model_allowance VALUES (current_date, repeat('0', 64), 1)",
    "DELETE FROM intake_model_allowance",
  ],
)
def test_the_app_role_cannot_touch_the_allowance_table(database: Database, statement: str) -> None:
  with (
    pytest.raises(ProgrammingError, match="permission denied"),
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(text(statement))
