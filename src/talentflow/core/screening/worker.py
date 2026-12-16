"""Read the consented CV and process it outside the queue transaction."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from talentflow.core.screening.inference import (
  EvaluationPolicy,
  Inference,
  Scored,
  Unavailable,
  Unusable,
  UnusableReason,
  valid_model_input,
  verify,
)
from talentflow.core.screening.queue import JobOutcome, JobQueue, TriageReason
from talentflow.core.tenancy import CandidateId, RecruiterScope
from talentflow.lib.redaction import CandidateName


@dataclass(frozen=True)
class ScreeningInput:
  pdf: bytes = field(repr=False)
  name: CandidateName = field(repr=False)
  policy: EvaluationPolicy


class ScreeningInputs(Protocol):
  def load(self, scope: RecruiterScope, candidate: CandidateId) -> ScreeningInput | None:
    """Read the Candidate's consented CV and scoring policy in a scoped transaction."""
    ...


def _triage(unusable: Unusable) -> TriageReason:
  match unusable.reason:
    case UnusableReason.malformed:
      return TriageReason.model_output_malformed
    case UnusableReason.score_out_of_range:
      return TriageReason.model_score_out_of_range
    case UnusableReason.evidence_not_on_page:
      return TriageReason.model_evidence_not_on_page
    case UnusableReason.unknown_criterion:
      return TriageReason.model_unknown_criterion


def screen(inference: Inference, pages: tuple[str, ...], policy: EvaluationPolicy) -> JobOutcome:
  """Evaluate `Profile.model` pages. Every failure goes to manual triage, never to a low score."""
  if not valid_model_input(pages):
    return TriageReason.invalid_model_input
  match inference.evaluate(pages, policy):
    case Scored() as scored:
      verified = verify(scored, pages, policy)
      return _triage(verified) if isinstance(verified, Unusable) else verified
    case Unusable() as unusable:
      return _triage(unusable)
    case Unavailable():
      return TriageReason.model_unavailable


def run_once(
  queue: JobQueue,
  inputs: ScreeningInputs,
  processor: Callable[[ScreeningInput], JobOutcome],
  poll_scope: RecruiterScope,
) -> bool:
  """Process one acquired lease. Unexpected errors leave the lease eligible for recovery."""
  claim = queue.claim(poll_scope)
  if claim is None:
    return False
  data = inputs.load(claim.scope, claim.candidate)
  outcome = TriageReason.input_unavailable if data is None else processor(data)
  queue.finish(claim, outcome)
  return True
