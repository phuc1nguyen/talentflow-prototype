"""Tenancy, part of the shared kernel.

Owns the Tenant, its Client Pods, the Confidentiality Tier, the Scope every database transaction
runs in, and the Tenant's AI scoring switch. Row-level security in Postgres enforces the Scope; this
package only names it.
"""

from talentflow.core.tenancy.model import (
  ActorId,
  AdminScope,
  AssignmentId,
  AssignmentScope,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  GuestReviewLinkId,
  JobId,
  RecruiterScope,
  RequisitionId,
  Scope,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
  TenantId,
  TypedId,
)
from talentflow.core.tenancy.switch import AiScoringSwitch, ai_scoring_switched

__all__ = [
  "ActorId",
  "AdminScope",
  "AiScoringSwitch",
  "AssignmentId",
  "AssignmentScope",
  "CandidateId",
  "ClientPodId",
  "ConfidentialityTier",
  "GuestReviewLinkId",
  "JobId",
  "RecruiterScope",
  "RequisitionId",
  "Scope",
  "ShortlistId",
  "ShortlistScope",
  "SourceShortlistId",
  "TenantId",
  "TypedId",
  "ai_scoring_switched",
]
