"""Joint one-way translation from upstream CV page text to the sharing read model."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import TypedDict, cast

from sqlalchemy import RowMapping

from talentflow.core.sharing.projection import (
  ApprovedShortlist as ApprovedShortlist,
)
from talentflow.core.sharing.projection import (
  GuestCandidate,
  GuestPage,
)
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  RequisitionId,
  SourceShortlistId,
  TenantId,
)
from talentflow.lib.redaction import CandidateName, Profile, Refused, redact

PROFILE_VERSION = "bp02-guest-baseline-v1"


@dataclass(frozen=True)
class Approval:
  tenant_id: TenantId
  client_pod_id: ClientPodId | None
  requisition_id: RequisitionId
  source_shortlist_id: SourceShortlistId
  revision: int
  confidentiality_tier: ConfidentialityTier
  approved_at: datetime
  approved_by_actor_id: ActorId


@dataclass(frozen=True)
class CandidatePages:
  candidate_id: CandidateId
  name: CandidateName = field(repr=False)
  pages: tuple[str, ...] = field(repr=False)


def prepare_approval(
  approval: Approval, candidates: tuple[CandidatePages, ...], *, redaction_version: str
) -> ApprovedShortlist | Refused:
  """The first refused CV holds the entire revision, including any previously prepared pages."""
  if not candidates or len({candidate.candidate_id for candidate in candidates}) != len(candidates):
    raise ValueError("An approval needs one or more distinct candidates")

  guest_candidates: list[GuestCandidate] = []
  for index, candidate in enumerate(candidates):
    if not any(page.strip() for page in candidate.pages):
      raise ValueError("A candidate needs extracted CV text")
    result = redact(candidate.pages, name=candidate.name, profile=Profile.guest)
    if isinstance(result, Refused):
      return result

    label = chr(ord("A") + index) if index < 26 else str(index + 1)
    guest_candidates.append(
      GuestCandidate(
        candidate_id=candidate.candidate_id,
        label=f"Candidate {label}",
        pages=tuple(GuestPage(number, text) for number, text in enumerate(result.pages, 1)),
      )
    )

  return ApprovedShortlist(
    tenant_id=approval.tenant_id,
    client_pod_id=approval.client_pod_id,
    requisition_id=approval.requisition_id,
    source_shortlist_id=approval.source_shortlist_id,
    revision=approval.revision,
    confidentiality_tier=approval.confidentiality_tier,
    approved_at=approval.approved_at,
    approved_by_actor_id=approval.approved_by_actor_id,
    redaction_profile="guest",
    redaction_version=redaction_version,
    candidates=tuple(guest_candidates),
  )


def to_record(approved: ApprovedShortlist) -> dict[str, object]:
  return {
    "tenant_id": approved.tenant_id.value,
    "source_shortlist_id": approved.source_shortlist_id.value,
    "revision": approved.revision,
    "client_pod_id": approved.client_pod_id.value if approved.client_pod_id else None,
    "requisition_id": approved.requisition_id.value,
    "confidentiality_tier": approved.confidentiality_tier.value,
    "approved_at": approved.approved_at,
    "approved_by_actor_id": approved.approved_by_actor_id.value,
    "redaction_profile": approved.redaction_profile,
    "redaction_version": approved.redaction_version,
    "candidates": [
      {
        "candidate_id": candidate.candidate_id.value,
        "label": candidate.label,
        "pages": [{"page_number": page.page_number, "text": page.text} for page in candidate.pages],
      }
      for candidate in approved.candidates
    ],
  }


def from_record(row: RowMapping) -> ApprovedShortlist:
  stored_candidates = cast("list[_CandidateRecord]", row["candidates"])
  return ApprovedShortlist(
    tenant_id=TenantId(row["tenant_id"]),
    client_pod_id=ClientPodId(row["client_pod_id"]) if row["client_pod_id"] else None,
    requisition_id=RequisitionId(row["requisition_id"]),
    source_shortlist_id=SourceShortlistId(row["source_shortlist_id"]),
    revision=row["revision"],
    confidentiality_tier=ConfidentialityTier(row["confidentiality_tier"]),
    approved_at=row["approved_at"],
    approved_by_actor_id=ActorId(row["approved_by_actor_id"]),
    redaction_profile="guest",  # The schema permits only the guest profile.
    redaction_version=row["redaction_version"],
    candidates=tuple(
      GuestCandidate(
        candidate_id=CandidateId(candidate["candidate_id"]),
        label=candidate["label"],
        pages=tuple(GuestPage(page["page_number"], page["text"]) for page in candidate["pages"]),
      )
      for candidate in stored_candidates
    ),
  )


class _PageRecord(TypedDict):
  page_number: int
  text: str


class _CandidateRecord(TypedDict):
  candidate_id: str
  label: str
  pages: list[_PageRecord]
