"""Admit an upload, its Candidate and its hand-off to screening in one scoped transaction."""

import json
from collections.abc import Callable, Collection, Mapping
from hashlib import sha256
from typing import Any, NotRequired, TypedDict, cast
from uuid import uuid4

from sqlalchemy import Connection, Row, func, select
from sqlalchemy.dialects.postgresql import insert

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.tables import (
  candidate_details,
  candidates,
  cv_uploads,
  requisitions,
)
from talentflow.core.intake.model import (
  CvUpload,
  IntakeFailure,
  ModelChoice,
  RealModelRequest,
  RequisitionChoice,
  valid_operation_key,
)
from talentflow.core.intake.ports import (
  ConsentedCv,
  HandedOff,
  RequisitionCriterion,
  RequisitionPolicy,
  ScreeningHandoff,
  ScreeningRequest,
)
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  RequisitionId,
)
from talentflow.lib.redaction import CandidateName

type BindHandoff = Callable[[Connection], ScreeningHandoff]


class _CriterionRecord(TypedDict):
  key: str
  points: int
  span: str
  label: NotRequired[str]


def _fingerprint(
  requisition: RequisitionId,
  policy_version: str,
  upload: CvUpload,
  cv_sha256: str,
  real_model: RealModelRequest | None,
) -> str:
  # File hashing and canonical request hashing are separate. Hashes are never returned to callers.
  # A request for the real model extends the payload, so receipts recorded before it still match.
  payload: tuple[object, ...] = (
    requisition.value,
    policy_version,
    cv_sha256,
    upload.filename,
    upload.name.family,
    upload.name.middle,
    upload.name.given,
    upload.tier.value,
    None if upload.consent_stamped else upload.consent_at.isoformat(),
  )
  if real_model is not None:
    payload += (ModelChoice.real.value,)
  return sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _candidate_name(row: Row[*tuple[Any, ...]]) -> CandidateName:
  return CandidateName(
    row.family_name,
    row.middle_name,
    row.given_name,
    row.family_accent_free,
    row.middle_accent_free,
    row.given_accent_free,
  )


class BoundCandidates:
  """Read a consented CV on the caller's recruiter-scoped connection."""

  def __init__(self, connection: Connection) -> None:
    self._connection = connection

  def consented_cv(self, job: JobId) -> ConsentedCv | None:
    row = self._connection.execute(
      select(
        cv_uploads.c.candidate_id,
        cv_uploads.c.requisition_id,
        cv_uploads.c.policy_version,
        cv_uploads.c.criteria,
        cv_uploads.c.confidentiality_tier,
        candidate_details,
      )
      .join(
        candidate_details,
        (candidate_details.c.tenant_id == cv_uploads.c.tenant_id)
        & (candidate_details.c.candidate_id == cv_uploads.c.candidate_id),
      )
      .where(cv_uploads.c.job_id == job.value)
    ).one_or_none()
    if row is None:
      return None
    criteria = cast("list[_CriterionRecord]", row.criteria)
    return ConsentedCv(
      candidate=CandidateId(row.candidate_id),
      requisition=RequisitionId(row.requisition_id),
      pdf=row.content,
      name=_candidate_name(row),
      policy=RequisitionPolicy(
        row.policy_version,
        tuple(RequisitionCriterion(**criterion) for criterion in criteria),
      ),
      tier=ConfidentialityTier(row.confidentiality_tier),
    )


class IntakeStore:
  def __init__(self, database: Database, handoff: BindHandoff) -> None:
    self._database = database
    self._handoff = handoff

  def requisitions(self, scope: RecruiterScope) -> tuple[RequisitionChoice, ...]:
    with self._database.transaction(scope) as connection:
      rows = connection.execute(
        select(requisitions.c.id, requisitions.c.title).order_by(
          requisitions.c.title, requisitions.c.id
        )
      )
      return tuple(RequisitionChoice(RequisitionId(row.id), row.title) for row in rows)

  def consented_cv(self, scope: RecruiterScope, job: JobId) -> ConsentedCv | None:
    with self._database.transaction(scope) as connection:
      return BoundCandidates(connection).consented_cv(job)

  def handed_off(self, scope: RecruiterScope, jobs: Collection[JobId]) -> Mapping[JobId, HandedOff]:
    with self._database.transaction(scope) as connection:
      rows = connection.execute(
        select(
          cv_uploads.c.job_id,
          requisitions.c.title,
          candidate_details.c.family_name,
          candidate_details.c.middle_name,
          candidate_details.c.given_name,
        )
        .join(
          requisitions,
          (requisitions.c.tenant_id == cv_uploads.c.tenant_id)
          & (requisitions.c.id == cv_uploads.c.requisition_id),
        )
        .outerjoin(
          candidate_details,
          (candidate_details.c.tenant_id == cv_uploads.c.tenant_id)
          & (candidate_details.c.candidate_id == cv_uploads.c.candidate_id),
        )
        .where(cv_uploads.c.job_id.in_([job.value for job in jobs]))
      )
      return {
        JobId(row.job_id): HandedOff(
          " ".join(part for part in (row.family_name, row.middle_name, row.given_name) if part)
          or None,
          row.title,
        )
        for row in rows
      }

  def scoring_model(self, scope: RecruiterScope, job: JobId) -> ModelChoice | None:
    """The model Intake asked Screening to score the upload handed off as `job` with."""
    with self._database.transaction(scope) as connection:
      model = connection.scalar(
        select(cv_uploads.c.scoring_model).where(cv_uploads.c.job_id == job.value)
      )
    return ModelChoice(model) if model is not None else None

  def real_model_runs_left(self, scope: RecruiterScope, request: RealModelRequest) -> int:
    """How many more Sample CVs `request.visitor` may score with the real model today."""
    with self._database.transaction(scope) as connection:
      return connection.execute(
        select(func.app.real_model_runs_left(request.visitor, request.per_visitor, request.total))
      ).scalar_one()

  def submit(
    self,
    scope: RecruiterScope,
    actor_id: ActorId,
    requisition_id: RequisitionId,
    operation_key: str,
    upload: CvUpload,
    real_model: RealModelRequest | None = None,
  ) -> JobId | IntakeFailure:
    """Admit `upload` and hand it to Screening. With `real_model`, a CV below Confidentiality Tier
    3 takes one run of the real-model allowance and asks for the real model; without a run left
    it asks for the mock. An exact retry replays the first job and takes no run."""
    if not valid_operation_key(operation_key):
      raise ValueError("Invalid intake operation key")
    if upload.tier > scope.clearance:
      return IntakeFailure.unavailable

    cv_sha256 = sha256(upload.content).hexdigest()
    receipt = {
      "tenant_id": scope.tenant.value,
      "requester_id": actor_id.value,
      "operation_key": operation_key,
    }
    with self._database.transaction(scope) as connection:
      requisition = connection.execute(
        select(requisitions).where(
          requisitions.c.tenant_id == scope.tenant.value,
          requisitions.c.id == requisition_id.value,
        )
      ).one_or_none()
      if requisition is None:
        return IntakeFailure.unavailable
      fingerprint = _fingerprint(
        requisition_id, requisition.policy_version, upload, cv_sha256, real_model
      )
      prior = _replay(connection, receipt, fingerprint)
      if prior is not None:
        return prior

      # A refused Candidate or a lost race must leave no Candidate, job or upload behind.
      attempt = connection.begin_nested()
      candidate = _candidate(connection, scope, upload, cv_sha256)
      if isinstance(candidate, IntakeFailure):
        attempt.rollback()
        return candidate
      model = (
        ModelChoice.real
        if real_model is not None
        and upload.tier < ConfidentialityTier.exec_band_l9
        and _take_real_model_run(connection, real_model)
        else ModelChoice.mock
      )
      pod = ClientPodId(requisition.pod_id) if requisition.pod_id is not None else None
      handoff = self._handoff(connection)
      job = handoff.request(
        scope, ScreeningRequest(candidate, requisition_id, actor_id, pod, upload.tier, model)
      )
      recorded = connection.execute(
        insert(cv_uploads)
        .values(
          **receipt,
          candidate_id=candidate.value,
          pod_id=requisition.pod_id,
          confidentiality_tier=upload.tier.value,
          requisition_id=requisition_id.value,
          filename=upload.filename,
          pdpa_consent_ts=upload.consent_at,
          policy_version=requisition.policy_version,
          criteria=requisition.criteria,
          fingerprint=fingerprint,
          job_id=job.value,
          scoring_model=model,
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "requester_id", "operation_key"])
        .returning(cv_uploads.c.job_id)
      ).scalar_one_or_none()
      if recorded is None:
        attempt.rollback()
        return _replay(connection, receipt, fingerprint) or IntakeFailure.unavailable
      attempt.commit()
    handoff.committed()
    return job


def _take_real_model_run(connection: Connection, request: RealModelRequest) -> bool:
  """Count one run against today's allowance, or return False once either cap is reached. It
  takes a lock held until the upload commits, so concurrent takes never pass a cap."""
  return connection.execute(
    select(func.app.take_real_model_run(request.visitor, request.per_visitor, request.total))
  ).scalar_one()


def _replay(
  connection: Connection, receipt: dict[str, str], fingerprint: str
) -> JobId | IntakeFailure | None:
  prior = connection.execute(
    select(cv_uploads.c.fingerprint, cv_uploads.c.job_id).filter_by(**receipt)
  ).one_or_none()
  if prior is None:
    return None
  return JobId(prior.job_id) if prior.fingerprint == fingerprint else IntakeFailure.conflict


def _candidate(
  connection: Connection, scope: RecruiterScope, upload: CvUpload, cv_sha256: str
) -> CandidateId | IntakeFailure:
  """The Tenant's one Candidate for this CV, created with the upload's name and tier if new."""
  name = upload.name.for_redaction()
  created = connection.execute(
    insert(candidates)
    .values(
      tenant_id=scope.tenant.value,
      id=f"cand_{uuid4().hex}",
      confidentiality_tier=upload.tier.value,
      cv_sha256=cv_sha256,
    )
    .on_conflict_do_nothing(index_elements=["tenant_id", "cv_sha256"])
    .returning(candidates.c.id)
  ).scalar_one_or_none()
  if created is not None:
    connection.execute(
      insert(candidate_details).values(
        tenant_id=scope.tenant.value,
        candidate_id=created,
        content=upload.content,
        family_name=name.family,
        middle_name=name.middle,
        given_name=name.given,
        family_accent_free=name.family_accent_free,
        middle_accent_free=name.middle_accent_free,
        given_accent_free=name.given_accent_free,
      )
    )
    return CandidateId(created)

  # Above Clearance or locked by another pod, the full record is invisible: refuse as unknown.
  existing = connection.execute(
    select(candidates.c.id, candidates.c.confidentiality_tier, candidate_details)
    .join(
      candidate_details,
      (candidate_details.c.tenant_id == candidates.c.tenant_id)
      & (candidate_details.c.candidate_id == candidates.c.id),
    )
    .where(candidates.c.tenant_id == scope.tenant.value, candidates.c.cv_sha256 == cv_sha256)
  ).one_or_none()
  if existing is None:
    return IntakeFailure.unavailable
  if existing.confidentiality_tier != upload.tier.value or _candidate_name(existing) != name:
    return IntakeFailure.conflict
  return CandidateId(existing.id)
