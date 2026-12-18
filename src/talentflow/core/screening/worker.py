"""Read the consented CV and process it outside the queue transaction."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from talentflow.core.screening.events import job_exhausted, job_screened
from talentflow.core.screening.inference import (
  EvaluationPolicy,
  Inference,
  Inferred,
  Scored,
  Unavailable,
  Unusable,
  valid_model_input,
  verify,
)
from talentflow.core.screening.model import ScoringModel
from talentflow.core.screening.queue import (
  ClaimedJob,
  ExhaustedJob,
  JobOutcome,
  JobQueue,
  Screened,
  TriageReason,
  job_outcome,
)
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import ConfidentialityTier, JobId, RecruiterScope, RequisitionId
from talentflow.lib.redaction import CandidateName


@dataclass(frozen=True)
class ScreeningInput:
  pdf: bytes = field(repr=False)
  name: CandidateName = field(repr=False)
  policy: EvaluationPolicy
  requisition: RequisitionId
  tier: ConfidentialityTier
  ai_scoring_enabled: bool
  """The Tenant's AI scoring switch, read with the CV, so a job loaded after it went off is
  triaged."""
  model: ScoringModel
  """The Scoring model the job asked for when it was queued."""


class ScreeningInputs(Protocol):
  def load(self, scope: RecruiterScope, job: JobId) -> ScreeningInput | None:
    """Read the job's consented CV, frozen Requisition policy, Scoring model and the Tenant's AI
    scoring switch in one scoped transaction."""
    ...


def infer(inference: Inference, pages: tuple[str, ...], policy: EvaluationPolicy) -> Screened:
  """Evaluate `Profile.model` pages and verify the result, timing the model."""
  if not valid_model_input(pages):
    return TriageReason.invalid_model_input
  started = time.perf_counter()
  reply = inference.evaluate(pages, policy)
  latency_ms = (time.perf_counter() - started) * 1000
  match reply.outcome:
    case Scored() as scored:
      verified = verify(scored, pages, policy)
    case Unusable() | Unavailable() as failed:
      verified = failed
  text_pages = sum(1 for page in pages if page.strip())
  return Inferred(verified, len(pages), text_pages, latency_ms, reply.usage)


def screen(inference: Inference, pages: tuple[str, ...], policy: EvaluationPolicy) -> JobOutcome:
  """Evaluate `Profile.model` pages. Every failure goes to manual triage, never to a low score."""
  return job_outcome(infer(inference, pages, policy))


def _screened(
  data: ScreeningInput | None, processor: Callable[[ScreeningInput], Screened]
) -> Screened:
  """While the Tenant's AI scoring is off, the CV reaches neither Redaction nor a model."""
  if data is None:
    return TriageReason.input_unavailable
  if not data.ai_scoring_enabled:
    return TriageReason.ai_disabled
  return processor(data)


def run_once(
  queue: JobQueue,
  inputs: ScreeningInputs,
  processor: Callable[[ScreeningInput], Screened],
  poll_scope: RecruiterScope,
  events: EventSink,
) -> bool:
  """Process one acquired lease. Unexpected errors leave the lease eligible for recovery.

  An event is emitted only for an outcome the queue recorded, so a fenced-off retry emits none.
  """
  match queue.claim(poll_scope):
    case None:
      return False
    case ExhaustedJob() as exhausted:
      events.emit(job_exhausted(exhausted))
    case ClaimedJob() as claim:
      data = inputs.load(claim.scope, claim.id)
      screened = _screened(data, processor)
      if queue.finish(claim, job_outcome(screened)):
        requisition = data.requisition if data is not None else None
        events.emit(job_screened(claim, requisition, screened))
  return True
