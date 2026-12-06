"""Sharing reads only current, approved, guest-redacted Shortlist revisions."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  RequisitionId,
  SourceShortlistId,
  TenantId,
)


@dataclass(frozen=True)
class GuestPage:
  page_number: int
  text: str


@dataclass(frozen=True)
class GuestCandidate:
  candidate_id: CandidateId
  label: str
  pages: tuple[GuestPage, ...]


@dataclass(frozen=True)
class ApprovedShortlist:
  tenant_id: TenantId
  client_pod_id: ClientPodId | None
  requisition_id: RequisitionId
  source_shortlist_id: SourceShortlistId
  revision: int
  confidentiality_tier: ConfidentialityTier
  approved_at: datetime
  approved_by_actor_id: ActorId
  redaction_profile: Literal["guest"]
  redaction_version: str
  candidates: tuple[GuestCandidate, ...]


class ApprovedShortlists(Protocol):
  def list_available(self, scope: RecruiterScope) -> tuple[ApprovedShortlist, ...]:
    """List active approved revisions within the Recruiter's Tenant, Client Pod and Clearance."""
    ...

  def get(
    self, scope: RecruiterScope, source_shortlist_id: SourceShortlistId, revision: int
  ) -> ApprovedShortlist | None:
    """Load one exact eligible revision. Absent, denied and withdrawn all return None."""
    ...
