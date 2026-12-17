"""The usage events 04 CV Screening emits, built from the outcome each step owns."""

from talentflow.core.screening.inference import Evaluation, Unavailable, Unusable
from talentflow.core.screening.queue import (
  ClaimedJob,
  ExhaustedJob,
  Retried,
  Screened,
  TriageReason,
)
from talentflow.core.screening.review import Approval, Disposition, ReviewFailure
from talentflow.core.telemetry import PropertyValue, TelemetryEvent, TenantContext, UiTrigger
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ClientPodId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  RequisitionId,
  TenantId,
)

UPLOAD_CV = UiTrigger("upload_cv")
SAVE_DISPOSITION = UiTrigger("save_disposition")
APPROVE_REVISION = UiTrigger("approve_revision")
RETRY_JOB = UiTrigger("retry_job")


def _context(tenant: TenantId, pod: ClientPodId | None) -> TenantContext:
  return TenantContext(tenant.ref, pod.ref if pod is not None else None)


def _tier(tier: ConfidentialityTier) -> dict[str, PropertyValue]:
  """The job's Confidentiality Tier, so a reader can hide it above a Recruiter's Clearance."""
  return {"confidentiality_tier": int(tier)}


def job_queued(
  tenant: TenantId,
  pod: ClientPodId | None,
  job: JobId,
  candidate: CandidateId,
  requisition: RequisitionId,
  tier: ConfidentialityTier,
) -> TelemetryEvent:
  return TelemetryEvent(
    "screening.job_queued",
    _context(tenant, pod),
    {"job": job.ref, "candidate": candidate.ref, "requisition": requisition.ref} | _tier(tier),
    UPLOAD_CV,
  )


def job_screened(
  job: ClaimedJob, requisition: RequisitionId | None, screened: Screened
) -> TelemetryEvent:
  """The requisition is unknown only when the job's input could not be read."""
  refs: dict[str, PropertyValue] = {"job": job.id.ref, "candidate": job.candidate.ref}
  refs |= _tier(job.tier)
  if requisition is not None:
    refs["requisition"] = requisition.ref
  context = _context(job.scope.tenant, job.pod)
  if isinstance(screened, TriageReason):
    return TelemetryEvent("screening.job_triaged", context, refs | {"reason": screened})
  usage = screened.usage
  call: dict[str, PropertyValue] = {
    "page_count": screened.page_count,
    "text_page_count": screened.text_page_count,
    "latency_ms": screened.latency_ms,
    "token_cost_usd": usage.token_cost_usd,
    "prompt_tokens": usage.prompt_tokens,
    "completion_tokens": usage.completion_tokens,
    "provider": usage.provider,
  }
  match screened.result:
    case Evaluation() as evaluation:
      measured: dict[str, PropertyValue] = {
        "band": evaluation.band,
        "score": evaluation.score,
        "matched_criteria": len({evidence.criterion for evidence in evaluation.matched}),
        "missing_criteria": len(evaluation.missing),
      }
      return TelemetryEvent("screening.evaluation_scored", context, refs | measured | call)
    case Unusable(reason=reason):
      return TelemetryEvent(
        "screening.evaluation_unusable", context, refs | {"reason": reason} | call
      )
    case Unavailable(reason=reason):
      return TelemetryEvent(
        "screening.inference_unavailable", context, refs | {"reason": reason} | call
      )


def job_exhausted(job: ExhaustedJob) -> TelemetryEvent:
  return TelemetryEvent(
    "screening.job_triaged",
    _context(job.tenant, job.pod),
    {
      "job": job.id.ref,
      "candidate": job.candidate.ref,
      "reason": TriageReason.attempts_exhausted,
    }
    | _tier(job.tier),
  )


def job_retried(retried: Retried, actor: ActorId) -> TelemetryEvent:
  return TelemetryEvent(
    "screening.job_retried",
    _context(retried.tenant, retried.pod),
    {"job": retried.id.ref, "actor": actor.ref, "reason": retried.reason} | _tier(retried.tier),
    RETRY_JOB,
  )


def disposition_saved(
  tenant: TenantId,
  pod: ClientPodId | None,
  job: JobId,
  tier: ConfidentialityTier,
  disposition: Disposition,
) -> TelemetryEvent:
  return TelemetryEvent(
    "screening.disposition_saved",
    _context(tenant, pod),
    {"job": job.ref, "actor": disposition.actor.ref, "decision": disposition.decision}
    | _tier(tier),
    SAVE_DISPOSITION,
  )


def approval_decided(
  scope: RecruiterScope, actor: ActorId, job: JobId, outcome: Approval | ReviewFailure
) -> TelemetryEvent:
  """A refusal may concern a job the Recruiter cannot see, so it names no Client Pod or tier."""
  match outcome:
    case Approval():
      return TelemetryEvent(
        "screening.revision_approved",
        _context(outcome.tenant, outcome.pod),
        {"job": job.ref, "source_shortlist": outcome.shortlist.ref, "actor": actor.ref}
        | _tier(outcome.tier),
        APPROVE_REVISION,
      )
    case ReviewFailure():
      return TelemetryEvent(
        "screening.approval_refused",
        _context(scope.tenant, None),
        {"job": job.ref, "actor": actor.ref, "reason": outcome},
        APPROVE_REVISION,
      )
