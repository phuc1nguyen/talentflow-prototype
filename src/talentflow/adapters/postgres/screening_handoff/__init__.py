"""The joint hand-off from Intake to Screening: the only code that knows both modules.

Intake admits a consented CV and asks for a Screening Job through its `ScreeningHandoff` port;
`BoundScreeningHandoff` inserts that job on the upload's connection. Screening reads its input
through its `ScreeningInputs` port; `HandedOffInputs` answers from Intake's `Candidates` port.
"""

from sqlalchemy import Connection

from talentflow.adapters.postgres.screening import BoundJobQueue
from talentflow.core.intake.ports import Candidates, ScreeningRequest
from talentflow.core.screening.inference import Criterion, EvaluationPolicy
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.tenancy import JobId, RecruiterScope


class BoundScreeningHandoff:
  def __init__(self, connection: Connection) -> None:
    self._queue = BoundJobQueue(connection)

  def request(self, scope: RecruiterScope, request: ScreeningRequest) -> JobId:
    return self._queue.enqueue(
      scope,
      pod=request.pod,
      tier=request.tier,
      candidate=request.candidate,
      requester=request.requester,
    )


class HandedOffInputs:
  def __init__(self, candidates: Candidates) -> None:
    self._candidates = candidates

  def load(self, scope: RecruiterScope, job: JobId) -> ScreeningInput | None:
    cv = self._candidates.consented_cv(scope, job)
    if cv is None:
      return None
    policy = EvaluationPolicy(
      cv.policy.version,
      tuple(
        Criterion(criterion.key, criterion.points, criterion.span)
        for criterion in cv.policy.criteria
      ),
    )
    return ScreeningInput(pdf=cv.pdf, name=cv.name, policy=policy)
