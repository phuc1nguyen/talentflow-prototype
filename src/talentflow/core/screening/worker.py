"""Read the consented CV and process it outside the queue transaction."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from talentflow.core.screening.inference import EvaluationPolicy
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
