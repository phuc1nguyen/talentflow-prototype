from datetime import UTC, datetime

from sqlalchemy import text
from support import Postgres, recruiter, seed_requisitions

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening_handoff import hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload, IntakeFailure
from talentflow.core.tenancy import ActorId, ClientPodId, ConfidentialityTier, JobId, RequisitionId


def test_admitted_job_keeps_its_policy_and_retry_checks_the_current_fingerprint(
  database: Database, postgres: Postgres
) -> None:
  seed_requisitions(postgres)
  scope = recruiter(ClientPodId("pod_7p2m"))
  actor = ActorId("act_2c7hn5q8")
  requisition = RequisitionId("req_2c7hn5q8")
  key = "13624579386245910847632547914209"
  upload = CvUpload(
    CandidateName("Nguyễn", None, "Mẫu"),
    "fixture-policy.pdf",
    b"%PDF-1.4\n",
    ConfidentialityTier.standard,
    datetime(2026, 12, 1, 9, tzinfo=UTC),
  )
  intake = IntakeStore(database, hand_off_to_screening(MemorySink()))
  job = intake.submit(scope, actor, requisition, key, upload)
  assert isinstance(job, JobId)

  with postgres.bypassing_rls() as owner:
    owner.execute(
      text("""
      UPDATE intake_requisitions
      SET policy_version = 'bp02-criteria-v2', criteria = criteria - 3
      WHERE id = 'req_2c7hn5q8'
    """)
    )

  assert intake.submit(scope, actor, requisition, key, upload) is IntakeFailure.conflict
  data = intake.consented_cv(scope, job)
  assert data is not None
  assert data.policy.version == "bp02-criteria-v1"
  assert len(data.policy.criteria) == 4
