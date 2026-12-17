"""The joint read from Sharing into Scorecards: the only code that knows both modules.

Scorecards asks for Candidates through its `PanelSources` port; `ApprovedPanelSources` answers
from Sharing's `ApprovedShortlists` port, so a Panel only ever snapshots guest-redacted pages of
an approved Shortlist revision the Recruiter may see (ADR 0003).
"""

from talentflow.core.scorecards.model import PanelPage, PanelSource
from talentflow.core.sharing.projection import ApprovedShortlist, ApprovedShortlists
from talentflow.core.tenancy import CandidateId, RecruiterScope, SourceShortlistId


def _sources(approved: ApprovedShortlist) -> tuple[PanelSource, ...]:
  return tuple(
    PanelSource(
      requisition_id=approved.requisition_id,
      client_pod_id=approved.client_pod_id,
      tier=approved.confidentiality_tier,
      source_shortlist_id=approved.source_shortlist_id,
      revision=approved.revision,
      candidate_id=candidate.candidate_id,
      candidate_label=candidate.label,
      pages=tuple(PanelPage(page.page_number, page.text) for page in candidate.pages),
    )
    for candidate in approved.candidates
  )


class ApprovedPanelSources:
  def __init__(self, shortlists: ApprovedShortlists) -> None:
    self._shortlists = shortlists

  def candidates(self, scope: RecruiterScope) -> tuple[PanelSource, ...]:
    return tuple(
      source for approved in self._shortlists.list_available(scope) for source in _sources(approved)
    )

  def get(
    self,
    scope: RecruiterScope,
    source_shortlist_id: SourceShortlistId,
    revision: int,
    candidate_id: CandidateId,
  ) -> PanelSource | None:
    approved = self._shortlists.get(scope, source_shortlist_id, revision)
    if approved is None:
      return None
    return next((s for s in _sources(approved) if s.candidate_id == candidate_id), None)
