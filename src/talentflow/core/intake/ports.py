"""What Intake needs from the module that screens a CV, and what it offers back."""

from dataclasses import dataclass, field
from typing import Protocol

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


class Candidates(Protocol):
  def consented_cv(self, scope: RecruiterScope, job: JobId) -> ConsentedCv | None:
    """The consented CV handed off as `job`, if `scope` may read the Candidate's full record."""
    ...
