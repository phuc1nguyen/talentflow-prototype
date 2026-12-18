"""What Intake needs from the module that screens a CV, and what it offers back."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from talentflow.core.intake.model import ModelChoice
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


@dataclass(frozen=True)
class ScreeningRequest:
  """An admitted CV to screen, with the scope the Screening Job keeps."""

  candidate: CandidateId
  requisition: RequisitionId
  requester: ActorId
  pod: ClientPodId | None
  tier: ConfidentialityTier
  model: ModelChoice


class ScreeningHandoff(Protocol):
  def request(self, scope: RecruiterScope, request: ScreeningRequest) -> JobId:
    """Record the request in the upload's transaction, so both commit or neither does."""
    ...

  def committed(self) -> None:
    """Called once the upload that made the request has committed, and never if it rolled back."""
    ...


@dataclass(frozen=True)
class RequisitionCriterion:
  key: str
  points: int
  span: str
  label: str | None = None


@dataclass(frozen=True)
class RequisitionPolicy:
  """The Requisition's policy as frozen when the CV was admitted."""

  version: str
  criteria: tuple[RequisitionCriterion, ...]


@dataclass(frozen=True)
class ConsentedCv:
  candidate: CandidateId
  requisition: RequisitionId
  pdf: bytes = field(repr=False)
  name: CandidateName = field(repr=False)
  policy: RequisitionPolicy
  tier: ConfidentialityTier


@dataclass(frozen=True)
class HandedOff:
  """The Candidate's display name, None while another Client Pod's Exclusivity Lock hides the
  full record, and the Requisition's title."""

  candidate_name: str | None
  requisition_title: str


class Candidates(Protocol):
  def consented_cv(self, scope: RecruiterScope, job: JobId) -> ConsentedCv | None:
    """The consented CV handed off as `job`, if `scope` may read the Candidate's full record."""
    ...

  def handed_off(self, scope: RecruiterScope, jobs: Collection[JobId]) -> Mapping[JobId, HandedOff]:
    """What `scope` may read of the uploads `jobs` were handed off from; a job whose upload is
    outside `scope` is absent."""
    ...
