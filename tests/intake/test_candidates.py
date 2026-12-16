"""A Candidate is held once per Tenant, found by its CV's sha256, and read through RLS."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from support import CARBON_BANK, OTHER_POD, REFERENCE_POD, Postgres, recruiter, seed_requisitions

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening_handoff import hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload, IntakeFailure
from talentflow.core.tenancy import ActorId, ConfidentialityTier, JobId, RequisitionId

ACTOR = ActorId("act_2c7hn5q8")
OTHER_ACTOR = ActorId("act_9k2mz7r6")
SHARE = RequisitionId("req_2c7hn5q8")
OTHER_SHARE = RequisitionId("req_9k2mz7r6")
BANK_SCREEN = RequisitionId("req_4d7yr5v2")
PDF = b"%PDF-1.7\nSynthetic Candidate de-duplication probe\n"
NAME = CandidateName("Trần", "Thị", "Hoa")
REFERENCE = recruiter(REFERENCE_POD, clearance=ConfidentialityTier.restricted)
OTHER = recruiter(OTHER_POD, clearance=ConfidentialityTier.restricted)
COUNTS = text("""
  SELECT (SELECT count(*) FROM intake_candidates),
    (SELECT count(*) FROM intake_cv_uploads), (SELECT count(*) FROM screening_jobs)
""")


@pytest.fixture
def intake(database: Database, postgres: Postgres) -> IntakeStore:
  seed_requisitions(postgres)
  return IntakeStore(database, hand_off_to_screening(MemorySink()))


def upload(
  tier: ConfidentialityTier = ConfidentialityTier.standard, name: CandidateName = NAME
) -> CvUpload:
  return CvUpload(name, "fixture-candidate.pdf", PDF, tier, datetime(2026, 12, 1, 9, tzinfo=UTC))


def key(sequence: int) -> str:
  return f"{sequence:032x}"


def counts(postgres: Postgres) -> tuple[int, ...]:
  with postgres.bypassing_rls() as connection:
    return tuple(connection.execute(COUNTS).one())


def test_the_same_cv_from_two_pods_is_one_candidate_with_two_jobs(intake: IntakeStore) -> None:
  first = intake.submit(REFERENCE, ACTOR, SHARE, key(1), upload())
  second = intake.submit(OTHER, OTHER_ACTOR, OTHER_SHARE, key(2), upload())
  assert isinstance(first, JobId) and isinstance(second, JobId) and first != second

  first_cv = intake.consented_cv(REFERENCE, first)
  second_cv = intake.consented_cv(OTHER, second)
  assert first_cv is not None and second_cv is not None
  assert first_cv.candidate == second_cv.candidate
  assert (first_cv.requisition, second_cv.requisition) == (SHARE, OTHER_SHARE)
  assert intake.consented_cv(OTHER, first) is None


def test_each_tenant_holds_its_own_candidate(intake: IntakeStore, postgres: Postgres) -> None:
  silico = intake.submit(REFERENCE, ACTOR, SHARE, key(1), upload())
  bank = intake.submit(recruiter(tenant=CARBON_BANK), ACTOR, BANK_SCREEN, key(1), upload())
  assert isinstance(silico, JobId) and isinstance(bank, JobId)
  assert counts(postgres) == (2, 2, 2)


@pytest.mark.parametrize(
  "changed",
  [
    pytest.param(upload(ConfidentialityTier.restricted), id="different-tier"),
    pytest.param(upload(name=CandidateName("Trần", None, "Hoa")), id="different-name"),
  ],
)
def test_a_cv_already_held_with_other_details_is_a_conflict(
  intake: IntakeStore, postgres: Postgres, changed: CvUpload
) -> None:
  assert isinstance(intake.submit(REFERENCE, ACTOR, SHARE, key(1), upload()), JobId)
  assert intake.submit(OTHER, OTHER_ACTOR, OTHER_SHARE, key(2), changed) is IntakeFailure.conflict
  assert counts(postgres) == (1, 1, 1)


def test_a_cv_held_above_clearance_is_unavailable(intake: IntakeStore, postgres: Postgres) -> None:
  held = intake.submit(REFERENCE, ACTOR, SHARE, key(1), upload(ConfidentialityTier.restricted))
  assert isinstance(held, JobId)
  lower = recruiter(OTHER_POD, clearance=ConfidentialityTier.standard)
  assert intake.submit(lower, OTHER_ACTOR, OTHER_SHARE, key(2), upload()) is (
    IntakeFailure.unavailable
  )
  assert counts(postgres) == (1, 1, 1)


def test_another_pods_lock_leaves_only_the_directory_row(
  intake: IntakeStore, database: Database, postgres: Postgres
) -> None:
  job = intake.submit(REFERENCE, ACTOR, SHARE, key(1), upload())
  assert isinstance(job, JobId)
  with postgres.bypassing_rls() as connection:
    candidate, taken_at = connection.execute(
      text("""
        INSERT INTO exclusivity_locks (tenant_id, candidate_id, client_pod_id)
        SELECT tenant_id, id, :pod FROM intake_candidates
        RETURNING candidate_id, taken_at
      """),
      {"pod": REFERENCE_POD.value},
    ).one()

  directory = text("SELECT id, locked_at, locked FROM intake_candidate_directory")
  record = text("SELECT id, confidentiality_tier, cv_sha256 FROM intake_candidates")
  details = text("SELECT count(*) FROM intake_candidate_details")
  with database.transaction(OTHER) as connection:
    assert connection.execute(directory).all() == [(candidate, taken_at, True)]
    assert connection.execute(record).all() == []
    assert connection.execute(details).scalar_one() == 0
  with database.transaction(REFERENCE) as connection:
    assert connection.execute(directory).all() == [(candidate, None, False)]
    assert [row.id for row in connection.execute(record)] == [candidate]
    assert connection.execute(details).scalar_one() == 1

  assert intake.submit(OTHER, OTHER_ACTOR, OTHER_SHARE, key(2), upload()) is (
    IntakeFailure.unavailable
  )
  assert counts(postgres) == (1, 1, 1)
