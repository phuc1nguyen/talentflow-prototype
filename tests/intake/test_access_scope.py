"""Admission and CV reads enforce scope through the restricted Postgres application login."""

from datetime import UTC, datetime

import pytest
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from support import CARBON_BANK, Postgres, recruiter, seed_requisitions

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening_handoff import hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload, IntakeFailure
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  RequisitionId,
)

POD = ClientPodId("pod_7p2m")
OTHER_POD = ClientPodId("pod_8v6n")
ACTOR = ActorId("act_2c7hn5q8")
REQ = RequisitionId("req_2c7hn5q8")
OTHER_REQ = RequisitionId("req_9k2mz7r6")
OPERATION = "13624579386245910847632547914209"
FRESH_OPERATION = "13624579386245910847632547914210"
PDF = b"%PDF-1.7\nSynthetic screening scope probe\n"
CONSENT = datetime(2026, 12, 1, 9, tzinfo=UTC)
FULL_SCOPE = recruiter(POD, OTHER_POD, clearance=ConfidentialityTier.restricted)

ADMISSION_COUNTS = text("""
  SELECT (SELECT count(*) FROM intake_cv_uploads),
    (SELECT count(*) FROM intake_candidates), (SELECT count(*) FROM screening_jobs),
    (SELECT count(*) FROM screening_evaluations)
""")

INSERT_UPLOAD = text("""
  INSERT INTO intake_cv_uploads (
    tenant_id, requester_id, operation_key, candidate_id, pod_id, confidentiality_tier,
    requisition_id, filename, pdpa_consent_ts, policy_version, criteria, fingerprint, job_id
  )
  SELECT requisition.tenant_id, :actor, :key, upload.candidate_id, :pod, :tier,
    requisition.id, 'fixture-scope.pdf', :consent,
    coalesce(:policy_version, requisition.policy_version),
    CASE WHEN :different_criteria THEN requisition.criteria - 0 ELSE requisition.criteria END,
    upload.fingerprint, 'job_scope_probe'
  FROM intake_requisitions AS requisition CROSS JOIN intake_cv_uploads AS upload
  WHERE requisition.id = :requisition
""")


@pytest.fixture
def intake(database: Database, postgres: Postgres) -> IntakeStore:
  seed_requisitions(postgres)
  return IntakeStore(database, hand_off_to_screening(MemorySink()))


def upload(
  tier: ConfidentialityTier = ConfidentialityTier.restricted, pdf: bytes = PDF
) -> CvUpload:
  return CvUpload(CandidateName("Nguyễn", None, "Mẫu"), "fixture-scope.pdf", pdf, tier, CONSENT)


def test_consented_cv_read_requires_tenant_pod_and_clearance(intake: IntakeStore) -> None:
  permitted = recruiter(POD, clearance=ConfidentialityTier.restricted)
  job = intake.submit(permitted, ACTOR, REQ, OPERATION, upload())
  assert isinstance(job, JobId)
  allowed = intake.consented_cv(permitted, job)
  assert allowed is not None
  assert (allowed.pdf, allowed.name.family, allowed.policy.version) == (
    PDF,
    "Nguyễn",
    "bp02-criteria-v1",
  )

  for denied in (
    recruiter(tenant=CARBON_BANK),
    recruiter(OTHER_POD),
    recruiter(),
    recruiter(POD, clearance=ConfidentialityTier.standard),
  ):
    assert intake.consented_cv(denied, job) is None, denied


@pytest.mark.parametrize(
  ("narrowed_scope", "target", "tier"),
  [
    pytest.param(
      recruiter(OTHER_POD, clearance=ConfidentialityTier.restricted),
      OTHER_REQ,
      ConfidentialityTier.restricted,
      id="narrowed-pod",
    ),
    pytest.param(
      recruiter(POD, OTHER_POD, clearance=ConfidentialityTier.standard),
      REQ,
      ConfidentialityTier.standard,
      id="narrowed-clearance",
    ),
  ],
)
def test_same_actor_retry_fails_closed_when_prior_receipt_is_outside_current_scope(
  intake: IntakeStore,
  database: Database,
  narrowed_scope: RecruiterScope,
  target: RequisitionId,
  tier: ConfidentialityTier,
) -> None:
  first = intake.submit(FULL_SCOPE, ACTOR, REQ, OPERATION, upload())
  assert isinstance(first, JobId)
  assert target in {requisition.id for requisition in intake.requisitions(narrowed_scope)}
  with database.transaction(narrowed_scope) as connection:
    visible = connection.execute(
      text("""
        SELECT job_id FROM intake_cv_uploads
        WHERE requester_id = :actor AND operation_key = :key
      """),
      {"actor": ACTOR.value, "key": OPERATION},
    ).first()
  assert visible is None

  allowed_upload = upload(tier)
  assert (
    intake.submit(narrowed_scope, ACTOR, target, OPERATION, allowed_upload)
    is IntakeFailure.unavailable
  )
  with database.transaction(FULL_SCOPE) as connection:
    assert tuple(connection.execute(ADMISSION_COUNTS).one()) == (1, 1, 1, 0)
  assert intake.submit(FULL_SCOPE, ACTOR, REQ, OPERATION, upload()) == first
  fresh_cv = upload(tier, b"%PDF-1.7\nSynthetic screening scope probe, second CV\n")
  fresh = intake.submit(narrowed_scope, ACTOR, target, FRESH_OPERATION, fresh_cv)
  assert isinstance(fresh, JobId) and fresh != first


@pytest.mark.parametrize(
  "overrides",
  [
    pytest.param({"tier": 3}, id="out-of-clearance"),
    pytest.param({"pod": OTHER_POD.value}, id="wrong-requisition-pod"),
    pytest.param({"policy_version": "bp02-criteria-v2"}, id="wrong-policy-version"),
    pytest.param({"different_criteria": True}, id="wrong-policy-criteria"),
  ],
)
def test_cv_insert_requires_row_scope_and_requisition_policy(
  intake: IntakeStore, database: Database, overrides: dict[str, object]
) -> None:
  original = intake.submit(FULL_SCOPE, ACTOR, REQ, OPERATION, upload())
  assert isinstance(original, JobId)
  values = {
    "pod": POD.value,
    "tier": ConfidentialityTier.restricted.value,
    "actor": ACTOR.value,
    "consent": CONSENT,
    "policy_version": None,
    "different_criteria": False,
    "requisition": REQ.value,
    "key": FRESH_OPERATION,
  }
  with (
    pytest.raises(
      DatabaseError, match='row-level security policy for table "intake_cv_uploads"'
    ) as denied,
    database.transaction(FULL_SCOPE) as connection,
  ):
    connection.execute(INSERT_UPLOAD, values | overrides)
  assert isinstance(denied.value.orig, InsufficientPrivilege)
  with database.transaction(FULL_SCOPE) as connection:
    assert tuple(connection.execute(ADMISSION_COUNTS).one()) == (1, 1, 1, 0)
