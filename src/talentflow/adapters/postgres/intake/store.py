"""Admit an upload and its operation receipt and queue row in one scoped transaction."""

import json
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, TypedDict, cast
from uuid import uuid4

from sqlalchemy import Connection, Row, Select, select
from sqlalchemy.dialects.postgresql import insert

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.tables import cv_uploads, operations, requisitions
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.core.intake.model import (
  CvUpload,
  IntakeFailure,
  RequisitionChoice,
  valid_operation_key,
)
from talentflow.core.screening.inference import Criterion, EvaluationPolicy
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  RequisitionId,
  TenantId,
)
from talentflow.lib.redaction import CandidateName


class _CriterionRecord(TypedDict):
  key: str
  points: int
  span: str


def _fingerprint(requisition: RequisitionId, policy_version: str, upload: CvUpload) -> str:
  # File hashing and canonical request hashing are separate. Hashes are never returned to callers.
  payload = (
    requisition.value,
    policy_version,
    sha256(upload.content).hexdigest(),
    upload.filename,
    upload.name.family,
    upload.name.middle,
    upload.name.given,
    upload.tier.value,
    upload.consent_at.isoformat(),
  )
  return sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _consented_source(
  tenant: TenantId, candidate: CandidateId
) -> Select[bytes, str, str, str, str, str, str]:
  return select(
    cv_uploads.c.content,
    cv_uploads.c.family_name,
    cv_uploads.c.middle_name,
    cv_uploads.c.given_name,
    cv_uploads.c.family_accent_free,
    cv_uploads.c.middle_accent_free,
    cv_uploads.c.given_accent_free,
  ).where(
    cv_uploads.c.tenant_id == tenant.value,
    cv_uploads.c.candidate_id == candidate.value,
    cv_uploads.c.pdpa_consent_ts.is_not(None),
  )


def _candidate_name(row: Row[*tuple[Any, ...]]) -> CandidateName:
  return CandidateName(
    row.family_name,
    row.middle_name,
    row.given_name,
    row.family_accent_free,
    row.middle_accent_free,
    row.given_accent_free,
  )


@dataclass(frozen=True)
class ConsentedCv:
  requisition: RequisitionId
  pdf: bytes = field(repr=False)
  name: CandidateName = field(repr=False)


class BoundConsentedCvs:
  """Load one consented source on the caller's recruiter-scoped connection."""

  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def load(
    self,
    tenant: TenantId,
    candidate: CandidateId,
    pod: ClientPodId | None,
    tier: ConfidentialityTier,
  ) -> ConsentedCv | None:
    row = self._connection.execute(
      _consented_source(tenant, candidate)
      .add_columns(cv_uploads.c.requisition_id)
      .where(
        cv_uploads.c.pod_id.is_not_distinct_from(pod.value if pod else None),
        cv_uploads.c.confidentiality_tier == tier.value,
      )
    ).one_or_none()
    if row is None:
      return None
    return ConsentedCv(RequisitionId(row.requisition_id), row.content, _candidate_name(row))


class IntakeStore:
  def __init__(self, database: Database, queue: PostgresJobQueue) -> None:
    self._database = database
    self._queue = queue

  def requisitions(self, scope: RecruiterScope) -> tuple[RequisitionChoice, ...]:
    with self._database.transaction(scope) as connection:
      rows = connection.execute(
        select(requisitions.c.id, requisitions.c.title).order_by(
          requisitions.c.title, requisitions.c.id
        )
      )
      return tuple(RequisitionChoice(RequisitionId(row.id), row.title) for row in rows)

  def submit(
    self,
    scope: RecruiterScope,
    actor_id: ActorId,
    requisition_id: RequisitionId,
    operation_key: str,
    upload: CvUpload,
  ) -> JobId | IntakeFailure:
    if not valid_operation_key(operation_key):
      raise ValueError("Invalid intake operation key")
    if upload.tier > scope.clearance:
      return IntakeFailure.unavailable

    tenant = scope.tenant.value
    with self._database.transaction(scope) as connection:
      requisition = connection.execute(
        select(requisitions).where(
          requisitions.c.tenant_id == tenant, requisitions.c.id == requisition_id.value
        )
      ).one_or_none()
      if requisition is None:
        return IntakeFailure.unavailable

      fingerprint = _fingerprint(requisition_id, requisition.policy_version, upload)
      job = JobId(f"job_{uuid4().hex}")
      receipt_values = {
        "tenant_id": tenant,
        "actor_id": actor_id.value,
        "operation_key": operation_key,
      }
      inserted = connection.execute(
        insert(operations)
        .values(
          **receipt_values,
          pod_id=requisition.pod_id,
          confidentiality_tier=upload.tier.value,
          fingerprint=fingerprint,
          job_id=job.value,
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "actor_id", "operation_key"])
        .returning(operations.c.job_id)
      ).scalar_one_or_none()
      if inserted is None:
        prior = connection.execute(select(operations).filter_by(**receipt_values)).one_or_none()
        if prior is None:
          return IntakeFailure.unavailable
        return JobId(prior.job_id) if prior.fingerprint == fingerprint else IntakeFailure.conflict

      candidate = CandidateId(f"cand_{uuid4().hex}")
      name = upload.name.for_redaction()
      connection.execute(
        cv_uploads.insert().values(
          tenant_id=tenant,
          candidate_id=candidate.value,
          pod_id=requisition.pod_id,
          confidentiality_tier=upload.tier.value,
          requisition_id=requisition_id.value,
          requester_id=actor_id.value,
          filename=upload.filename,
          content=upload.content,
          family_name=name.family,
          middle_name=name.middle,
          given_name=name.given,
          family_accent_free=name.family_accent_free,
          middle_accent_free=name.middle_accent_free,
          given_accent_free=name.given_accent_free,
          pdpa_consent_ts=upload.consent_at,
          policy_version=requisition.policy_version,
          criteria=requisition.criteria,
        )
      )
      self._queue.enqueue(
        connection,
        id=job,
        scope=scope,
        pod=ClientPodId(requisition.pod_id) if requisition.pod_id is not None else None,
        tier=upload.tier,
        candidate=candidate,
        requester=actor_id,
      )
      return job

  def load(self, scope: RecruiterScope, candidate: CandidateId) -> ScreeningInput | None:
    """Implement the screening input port using consented rows within requester scope."""
    with self._database.transaction(scope) as connection:
      row = connection.execute(
        _consented_source(scope.tenant, candidate).add_columns(
          cv_uploads.c.policy_version, cv_uploads.c.criteria
        )
      ).one_or_none()
    if row is None:
      return None
    criteria = cast("list[_CriterionRecord]", row.criteria)
    return ScreeningInput(
      pdf=row.content,
      name=_candidate_name(row),
      policy=EvaluationPolicy(
        row.policy_version,
        tuple(Criterion(**criterion) for criterion in criteria),
      ),
    )
