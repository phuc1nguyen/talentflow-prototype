"""Commit live Screening approval and the corresponding guest projection together."""

from talentflow.adapters.pdf import PdfRefusal, read_text_pages
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import BoundCandidates
from talentflow.adapters.postgres.screening import BoundScreeningApprovals, Replayed
from talentflow.core.screening.events import approval_decided
from talentflow.core.screening.review import Approval, ReviewFailure
from talentflow.core.sharing.projection import ApprovedShortlist
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import ActorId, JobId, RecruiterScope
from talentflow.lib.redaction import Refused

from .preparation import PROFILE_VERSION, CandidatePages, prepare_approval
from .preparation import Approval as ProjectionApproval
from .store import ProjectionWriter


class _PreparationFailed(Exception):
  def __init__(self, reason: ReviewFailure) -> None:
    super().__init__(reason.value)
    self.reason = reason


def _matches(recorded: ApprovedShortlist, expected: ProjectionApproval, source: Approval) -> bool:
  return (
    recorded.tenant_id == expected.tenant_id
    and recorded.client_pod_id == expected.client_pod_id
    and recorded.requisition_id == expected.requisition_id
    and recorded.confidentiality_tier == expected.confidentiality_tier
    and recorded.approved_at == expected.approved_at
    and recorded.approved_by_actor_id == expected.approved_by_actor_id
    and tuple(candidate.candidate_id for candidate in recorded.candidates) == (source.candidate,)
  )


class PostgresShortlistApprovals:
  def __init__(self, database: Database, events: EventSink) -> None:
    self._database = database
    self._events = events

  def approve(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    job_id: JobId,
    expected_revision: int,
    rationale: str,
  ) -> Approval | ReviewFailure:
    outcome = self._approve(scope, actor, job_id, expected_revision, rationale)
    if isinstance(outcome, Replayed):
      return outcome.approval
    self._events.emit(approval_decided(scope, actor, job_id, outcome))
    return outcome

  def _approve(
    self,
    scope: RecruiterScope,
    actor: ActorId,
    job_id: JobId,
    expected_revision: int,
    rationale: str,
  ) -> Approval | Replayed | ReviewFailure:
    try:
      with self._database.transaction(scope) as connection:
        outcome = BoundScreeningApprovals(connection).approve(
          scope, actor, job_id, expected_revision, rationale
        )
        if isinstance(outcome, ReviewFailure):
          return outcome
        approval = outcome.approval if isinstance(outcome, Replayed) else outcome

        source = BoundCandidates(connection).consented_cv(job_id)
        if source is None:
          raise _PreparationFailed(ReviewFailure.release_refused)
        provenance = ProjectionApproval(
          tenant_id=approval.tenant,
          client_pod_id=approval.pod,
          requisition_id=source.requisition,
          source_shortlist_id=approval.shortlist,
          revision=approval.revision,
          confidentiality_tier=approval.tier,
          approved_at=approval.approved_at,
          approved_by_actor_id=approval.actor,
        )
        writer = ProjectionWriter(connection)
        recorded = writer.recorded(approval.shortlist, approval.revision)
        if recorded is not None:
          if not _matches(recorded, provenance, approval):
            raise _PreparationFailed(ReviewFailure.conflict)
          return outcome

        pages = read_text_pages(source.pdf)
        if isinstance(pages, PdfRefusal):
          raise _PreparationFailed(ReviewFailure.release_refused)
        prepared = prepare_approval(
          provenance,
          (CandidatePages(approval.candidate, source.name, pages),),
          redaction_version=PROFILE_VERSION,
        )
        if isinstance(prepared, Refused):
          raise _PreparationFailed(ReviewFailure.release_refused)
        writer.insert(prepared)
        return outcome
    except _PreparationFailed as error:
      # Returning from inside the transaction would commit Screening approval on refusal.
      return error.reason
