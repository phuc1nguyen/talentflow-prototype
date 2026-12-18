"""An Admin scope, against Postgres: its own Tenant's jobs and switch, and no Candidate data."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from support import ACTORS, CARBON_BANK, SILICO, Postgres, seed_requisitions

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue, PostgresScreeningReview
from talentflow.adapters.postgres.screening_handoff import hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload
from talentflow.core.screening.inference import Evaluation
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import ClaimedJob
from talentflow.core.screening.review import Decision
from talentflow.core.tenancy import AdminScope, ConfidentialityTier, JobId, RequisitionId, Scope

SILICO_ADMIN = AdminScope(SILICO)
CARBON_BANK_ADMIN = AdminScope(CARBON_BANK)
UPLOADS = (
  ("SI_RECRUITER", "req_2c7hn5q8", ConfidentialityTier.standard),
  ("SI_RECRUITER_OTHER_POD", "req_9k2mz7r6", ConfidentialityTier.restricted),
  ("CB_T3", "req_4d7yr5v2", ConfidentialityTier.exec_band_l9),
)
CANDIDATE_TABLES = (
  "intake_candidates",
  "intake_candidate_details",
  "intake_cv_uploads",
  "screening_evaluations",
  "screening_dispositions",
  "screening_approvals",
)
RETRY = text("""
  UPDATE screening_jobs SET status = 'queued', attempt = 0, triage_reason = NULL
  WHERE id = :job
""")


@pytest.fixture
def jobs(database: Database, postgres: Postgres) -> dict[str, JobId]:
  """One job per upload, by actor alias: two Silico Client Pods and Carbon Bank at Tier 3. The
  first is scored and has a Disposition."""
  seed_requisitions(postgres)
  intake = IntakeStore(database, hand_off_to_screening(MemorySink()))
  submitted: dict[str, JobId] = {}
  for sequence, (alias, requisition, tier) in enumerate(UPLOADS):
    actor = ACTORS[alias]
    upload = CvUpload(
      CandidateName("Trương", "Thị", ("Hoa", "Lan", "Mai")[sequence]),
      "synthetic-admin-scope.pdf",
      f"%PDF-1.7\nSynthetic admin scope probe {sequence}\n".encode(),
      tier,
      datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    job = intake.submit(
      actor.scope, actor.actor_id, RequisitionId(requisition), f"{sequence:032x}", upload
    )
    assert isinstance(job, JobId)
    submitted[alias] = job
  reference = ACTORS["SI_RECRUITER"]
  claim = PostgresJobQueue(database).claim(reference.scope)
  assert isinstance(claim, ClaimedJob)
  evaluation = Evaluation("synthetic-v1", 1.0, Band.strong, (), (), "synthetic-model", ("p",))
  assert PostgresJobQueue(database).finish(claim, evaluation)
  PostgresScreeningReview(database, MemorySink()).save_disposition(
    reference.scope, reference.actor_id, claim.id, 0, Decision.shortlist, "Synthetic rationale"
  )
  return submitted


def triage(postgres: Postgres, job: JobId, reason: str) -> None:
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        UPDATE screening_jobs SET status = 'triage', attempt = 1, triage_reason = :reason
        WHERE id = :job
      """),
      {"job": job.value, "reason": reason},
    )


def visible_jobs(database: Database, scope: AdminScope) -> set[str]:
  with database.transaction(scope) as connection:
    return set(connection.scalars(text("SELECT id FROM screening_jobs")))


def test_an_admin_reads_every_pod_and_tier_of_its_own_tenants_jobs_and_none_of_the_other(
  database: Database, jobs: dict[str, JobId]
) -> None:
  silico = {jobs["SI_RECRUITER"].value, jobs["SI_RECRUITER_OTHER_POD"].value}

  assert visible_jobs(database, SILICO_ADMIN) == silico
  assert visible_jobs(database, CARBON_BANK_ADMIN) == {jobs["CB_T3"].value}


@pytest.mark.parametrize("table", CANDIDATE_TABLES)
def test_an_admin_reads_no_candidate_cv_evaluation_or_disposition_row(
  database: Database, postgres: Postgres, jobs: dict[str, JobId], table: str
) -> None:
  with postgres.bypassing_rls() as superuser:
    present = superuser.scalar(text(f"SELECT count(*) FROM {table}"))
  with database.transaction(SILICO_ADMIN) as connection:
    seen = connection.scalar(text(f"SELECT count(*) FROM {table}"))

  assert seen == 0
  if table != "screening_approvals":
    assert present, "the fixture must seed rows the Admin could have seen"


def switch(database: Database, scope: Scope, tenant: str, enabled: bool) -> int:
  with database.transaction(scope) as connection:
    return connection.execute(
      text("UPDATE tenants SET ai_scoring_enabled = :enabled WHERE id = :tenant"),
      {"enabled": enabled, "tenant": tenant},
    ).rowcount


def switches(postgres: Postgres) -> dict[str, bool]:
  with postgres.bypassing_rls() as superuser:
    rows = superuser.execute(text("SELECT id, ai_scoring_enabled FROM tenants"))
    return {row.id: row.ai_scoring_enabled for row in rows}


def test_every_tenant_starts_with_ai_scoring_on(postgres: Postgres) -> None:
  assert switches(postgres) == {CARBON_BANK.value: True, SILICO.value: True}


def test_an_admin_switches_only_its_own_tenant(database: Database, postgres: Postgres) -> None:
  assert switch(database, SILICO_ADMIN, CARBON_BANK.value, False) == 0
  assert switch(database, SILICO_ADMIN, SILICO.value, False) == 1

  assert switches(postgres) == {CARBON_BANK.value: True, SILICO.value: False}


@pytest.mark.parametrize("alias", sorted(ACTORS))
def test_a_recruiter_cannot_switch_ai_scoring(
  database: Database, postgres: Postgres, alias: str
) -> None:
  scope = ACTORS[alias].scope

  assert switch(database, scope, scope.tenant.value, False) == 0
  assert switches(postgres)[scope.tenant.value] is True


def test_an_admin_can_change_no_other_tenant_column(database: Database) -> None:
  with (
    pytest.raises(DatabaseError, match="permission denied"),
    database.transaction(SILICO_ADMIN) as connection,
  ):
    connection.execute(text("UPDATE tenants SET name = 'Renamed' WHERE id = 'ten_silico'"))


@pytest.mark.parametrize(
  ("reason", "retried"),
  [
    ("ai_disabled", 1),
    ("model_unavailable", 1),
    ("attempts_exhausted", 1),
    ("unreadable_pdf", 0),
    ("model_input_refused", 0),
    ("model_evidence_not_on_page", 0),
    ("model_no_evidence", 1),
  ],
)
def test_the_database_lets_an_admin_retry_only_a_retryable_triage(
  database: Database, postgres: Postgres, jobs: dict[str, JobId], reason: str, retried: int
) -> None:
  job = jobs["SI_RECRUITER_OTHER_POD"]
  triage(postgres, job, reason)

  with database.transaction(SILICO_ADMIN) as connection:
    assert connection.execute(RETRY, {"job": job.value}).rowcount == retried


def test_an_admin_cannot_retry_the_other_tenants_job(
  database: Database, postgres: Postgres, jobs: dict[str, JobId]
) -> None:
  triage(postgres, jobs["CB_T3"], "model_unavailable")

  with database.transaction(SILICO_ADMIN) as connection:
    assert connection.execute(RETRY, {"job": jobs["CB_T3"].value}).rowcount == 0


def test_an_admin_can_only_requeue_a_retryable_job(
  database: Database, postgres: Postgres, jobs: dict[str, JobId]
) -> None:
  job = jobs["SI_RECRUITER"]
  triage(postgres, job, "model_unavailable")

  with (
    pytest.raises(DatabaseError, match="row-level security"),
    database.transaction(SILICO_ADMIN) as connection,
  ):
    connection.execute(
      text("UPDATE screening_jobs SET triage_reason = 'attempts_exhausted' WHERE id = :job"),
      {"job": job.value},
    )


def test_an_admin_scope_names_no_pod_and_no_clearance(database: Database) -> None:
  with database.transaction(SILICO_ADMIN) as connection:
    row = connection.execute(
      text("SELECT app.tenant_id(), app.pod_ids(), app.clearance(), app.is_admin()")
    ).one()

  assert tuple(row) == (SILICO.value, [], None, True)


@pytest.mark.parametrize("alias", ["SI_RECRUITER", "CB_T3"])
def test_a_recruiter_scope_is_never_an_admin(database: Database, alias: str) -> None:
  with database.transaction(ACTORS[alias].scope) as connection:
    assert connection.scalar(text("SELECT app.is_admin()")) is False
