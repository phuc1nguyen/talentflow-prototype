"""Tenancy, part of the shared kernel.

Owns the Tenant, its Client Pods, the Confidentiality Tier, and the Scope every database transaction
runs in. Row-level security in Postgres enforces the Scope; this package only names it.
"""

from talentflow.core.tenancy.model import (
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  Scope,
  ShortlistId,
  ShortlistScope,
  TenantId,
  TypedId,
)

__all__ = [
  "ClientPodId",
  "ConfidentialityTier",
  "RecruiterScope",
  "Scope",
  "ShortlistId",
  "ShortlistScope",
  "TenantId",
  "TypedId",
]
