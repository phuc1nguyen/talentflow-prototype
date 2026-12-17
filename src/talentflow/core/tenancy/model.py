"""Who may see what inside a Tenant: stored ids, the Confidentiality Tier, and the Scope.

A Scope is a plain value. A request builds it from a verified token; a worker rebuilds it from the
job row it claimed (ADR 0002). Either way the Postgres adapter sets the same transaction context
from it, so a Scope is the only thing the database ever trusts about who is asking.
"""

from dataclasses import dataclass
from enum import IntEnum
from typing import ClassVar

from talentflow.core.telemetry import Ref, RefKind


@dataclass(frozen=True)
class TypedId:
  """A stored id of one kind, such as `ten_silico`: a telemetry `Ref` as it is, never a name.

  Subclass it per kind and set `kind`. Every module's stored ids follow this shape, so an event
  takes `id.ref` and the database CHECK constraints accept what Python accepts.
  """

  kind: ClassVar[RefKind]
  value: str

  def __post_init__(self) -> None:
    if Ref(self.value).kind is not self.kind:
      raise ValueError(f"A {self.kind.name} id starts with {self.kind.value}_, got {self.value!r}")

  @property
  def ref(self) -> Ref:
    return Ref(self.value)


class TenantId(TypedId):
  kind = RefKind.tenant


class ClientPodId(TypedId):
  kind = RefKind.client_pod


class ShortlistId(TypedId):
  kind = RefKind.shortlist


class ActorId(TypedId):
  kind = RefKind.actor


class CandidateId(TypedId):
  kind = RefKind.candidate


class GuestReviewLinkId(TypedId):
  kind = RefKind.guest_review_link


class JobId(TypedId):
  kind = RefKind.job


class RequisitionId(TypedId):
  kind = RefKind.requisition


class SourceShortlistId(TypedId):
  kind = RefKind.source_shortlist


class AssignmentId(TypedId):
  kind = RefKind.assignment


class ConfidentialityTier(IntEnum):
  """How sensitive a Candidate's data is. Ordered: a Clearance of 2 sees tiers 1 and 2.

  The names are for code; labels shown to people come from the page, not from these names.
  """

  standard = 1
  restricted = 2
  exec_band_l9 = 3


@dataclass(frozen=True)
class RecruiterScope:
  """A Recruiter's reach: one Tenant, the Client Pods they work in, and their Clearance.

  A Carbon Bank Recruiter has no pods. An empty `pods` sees every Exclusivity Lock as held by
  another pod, which is what failing closed means for locks.
  """

  tenant: TenantId
  pods: frozenset[ClientPodId]
  clearance: ConfidentialityTier


@dataclass(frozen=True)
class ShortlistScope:
  """A Reviewer's reach: one Shortlist in one Tenant. No Clearance, so no Candidate row at all."""

  tenant: TenantId
  shortlist: ShortlistId


@dataclass(frozen=True)
class AssignmentScope:
  """A Reviewer scoring one Panel assignment in one Tenant. No Clearance, so no Candidate row."""

  tenant: TenantId
  assignment: AssignmentId


@dataclass(frozen=True)
class AdminScope:
  """A Tenant's Admin: the whole Tenant's screening queue and switches, but no Client Pods and no
  Clearance, so no Candidate, CV, Evaluation or Disposition row."""

  tenant: TenantId


type Scope = RecruiterScope | ShortlistScope | AssignmentScope | AdminScope
