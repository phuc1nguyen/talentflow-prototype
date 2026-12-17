"""Synthetic Stage 05 approvals. Safe pages are produced anew by the guest redactor."""

from dataclasses import dataclass
from datetime import UTC, datetime

from talentflow.adapters.postgres import Database
from talentflow.core.sharing.projection import ApprovedShortlist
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
from talentflow.lib.redaction import CandidateName, Refused

from .preparation import PROFILE_VERSION, Approval, CandidatePages, prepare_approval
from .seed_input import BILINGUAL_NAME_PARTS, BILINGUAL_PAGES, OVERLAP_PAGES
from .store import ProjectionWriter

INITIAL_APPROVED_AT = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
INITIAL_WITHDRAWN_AT = datetime(2026, 12, 1, 9, 45, tzinfo=UTC)


# Each authorized synthetic seed binding carries the approving principal separately from its scope.
@dataclass(frozen=True)
class _Approver:
  actor_id: ActorId
  scope: RecruiterScope
  pod_id: ClientPodId | None
  requisition_id: RequisitionId


def _fixture_approver(actor: str, tenant: str, pod: str | None, requisition: str) -> _Approver:
  pod_id = ClientPodId(pod) if pod else None
  scope = RecruiterScope(
    TenantId(tenant), frozenset({pod_id} if pod_id else ()), ConfidentialityTier.restricted
  )
  return _Approver(ActorId(actor), scope, pod_id, RequisitionId(requisition))


_REF = _fixture_approver("act_2c7hn5q8", "ten_silico", "pod_7p2m", "req_2c7hn5q8")
_OTHER = _fixture_approver("act_9k2mz7r6", "ten_silico", "pod_8v6n", "req_9k2mz7r6")
_CB = _fixture_approver("act_5y4js6t8", "ten_carbon_bank", None, "req_7w3vk2r9")
REFERENCE_SCOPE = _REF.scope
OTHER_POD_SCOPE = _OTHER.scope
CARBON_SCOPE = _CB.scope


@dataclass(frozen=True)
class _Fixture:
  approver: _Approver
  source_shortlist: str
  candidate: str
  revision: int = 1
  tier: ConfidentialityTier = ConfidentialityTier.standard
  page_four_suffix: str | None = None
  refused: bool = False
  withdrawn_at: datetime | None = None


_FIXTURES = {
  "SI_BASE_R1": _Fixture(_REF, "ssl_7f2pk4x8", "cand_9v3bn8h6"),
  "SI_BASE_R2": _Fixture(
    _REF, "ssl_7f2pk4x8", "cand_9v3bn8h6", revision=2, page_four_suffix="Revision two rehearsal"
  ),
  "SI_OTHER_PUBLICATION": _Fixture(
    _REF, "ssl_6b3zr7j2", "cand_8n9xr7b2", page_four_suffix="Separate publication control"
  ),
  "SI_OTHER_POD": _Fixture(_OTHER, "ssl_3v6nb2w9", "cand_4c8gv2d6"),
  "SI_WITHDRAWN": _Fixture(_REF, "ssl_9q4pn2s5", "cand_5g8pb4z2"),
  "SI_SEEDED_WITHDRAWN": _Fixture(
    _REF, "ssl_8q2vt7m4", "cand_7k4vs6n8", withdrawn_at=INITIAL_WITHDRAWN_AT
  ),
  "SI_REFUSED": _Fixture(_REF, "ssl_2t7jc4h9", "cand_6b4sj9n3", refused=True),
  "CB_CONTROL": _Fixture(
    _CB,
    "ssl_5d8mr3h7",
    "cand_6j8pz5m4",
    tier=ConfidentialityTier.restricted,
    page_four_suffix="Carbon panel access control",
  ),
}


def prep_fixture(
  name: str, *, approved_at: datetime = INITIAL_APPROVED_AT
) -> ApprovedShortlist | Refused:
  fixture = _FIXTURES[name]
  approver = fixture.approver
  pages: tuple[str, ...] = BILINGUAL_PAGES
  if fixture.refused:
    pages = OVERLAP_PAGES
  elif fixture.page_four_suffix is not None:
    pages = (*BILINGUAL_PAGES[:3], f"{BILINGUAL_PAGES[3]}\n{fixture.page_four_suffix}")
  return prepare_approval(
    Approval(
      tenant_id=approver.scope.tenant,
      client_pod_id=approver.pod_id,
      requisition_id=approver.requisition_id,
      source_shortlist_id=SourceShortlistId(fixture.source_shortlist),
      revision=fixture.revision,
      confidentiality_tier=fixture.tier,
      approved_at=approved_at,
      approved_by_actor_id=approver.actor_id,
    ),
    (CandidatePages(CandidateId(fixture.candidate), CandidateName(*BILINGUAL_NAME_PARTS), pages),),
    redaction_version=PROFILE_VERSION,
  )


def seed_stage05(database: Database) -> None:
  """Install the initial release-ready fixtures and the separate Carbon Bank control.

  The unapproved draft and the refused revision produce no projection. A withdrawn revision
  retains its provenance but is ineligible at the reader from its first appearance.
  """
  if not isinstance(prep_fixture("SI_REFUSED"), Refused):
    raise ValueError("The Stage 05 refusal control unexpectedly passed guest redaction")
  _write_fixtures(
    database,
    REFERENCE_SCOPE,
    ("SI_BASE_R1", "SI_OTHER_PUBLICATION", "SI_WITHDRAWN", "SI_SEEDED_WITHDRAWN"),
  )
  _write_fixtures(database, OTHER_POD_SCOPE, ("SI_OTHER_POD",))
  seed_carbon_control(database)


def seed_demo_shortlist(database: Database) -> None:
  """One approved Shortlist with guest pages for the Silico Recruiter in `pod_7p2m`, so the 05
  and 07 demos start from `just seed-demo` without screening a CV first."""
  _write_fixtures(database, REFERENCE_SCOPE, ("SI_BASE_R1",))


def seed_carbon_control(database: Database) -> None:
  """Install the independent integrated-tenant control for Stage 05 and panel authorization."""
  _write_fixtures(database, CARBON_SCOPE, ("CB_CONTROL",))


def approve_fixture_replacement(database: Database) -> None:
  """Approve the optional R2 fixture at the observed rehearsal time without changing R1."""
  _write_fixtures(database, REFERENCE_SCOPE, ("SI_BASE_R2",), observed_approval=True)


def _write_fixtures(
  database: Database,
  scope: RecruiterScope,
  names: tuple[str, ...],
  *,
  observed_approval: bool = False,
) -> None:
  approved_at = datetime.now(UTC) if observed_approval else INITIAL_APPROVED_AT
  with database.transaction(scope) as connection:
    writer = ProjectionWriter(connection)
    for name in names:
      prepared = prep_fixture(name, approved_at=approved_at)
      if isinstance(prepared, Refused):
        raise ValueError("A Stage 05 allowed fixture was refused by guest redaction")
      writer.seed(
        prepared,
        withdrawn_at=_FIXTURES[name].withdrawn_at,
        preserve_observed_approval_time=observed_approval,
      )
