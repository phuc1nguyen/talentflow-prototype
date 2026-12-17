"""Tenancy, part of the shared kernel.

Owns the Tenant, its Client Pods, the Confidentiality Tier, and the Scope every database transaction
runs in. Row-level security in Postgres enforces the Scope; this package only names it.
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

__all__ = [
  "ActorId",
  "AdminScope",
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
]
