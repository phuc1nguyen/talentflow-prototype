from datetime import UTC, datetime

from local_demo_db import install_demo_fixtures
from sqlalchemy import text
from support import Postgres, recruiter

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.core.intake.model import CandidateName, CvUpload, IntakeFailure
from talentflow.core.tenancy import ActorId, ClientPodId, ConfidentialityTier, JobId, RequisitionId


def test_admitted_job_keeps_its_policy_and_retry_checks_the_current_fingerprint(
  database: Database, postgres: Postgres
) -> None:
  install_demo_fixtures(postgres.owner_url)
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
  queue = PostgresJobQueue(database)
  intake = IntakeStore(database, queue)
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
  claim = queue.claim(scope)
  assert claim is not None and claim.id == job
  data = intake.load(claim.scope, claim.candidate)
  assert data is not None
  assert data.policy.ref == "bp02-criteria-v1"
  assert len(data.policy.criteria) == 4
