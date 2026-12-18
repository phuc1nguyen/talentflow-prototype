"""The joint hand-off from Intake to Screening: the only code that knows both modules.

Intake admits a consented CV and asks for a Screening Job through its `ScreeningHandoff` port;
`BoundScreeningHandoff` inserts that job, with the Scoring model Intake granted, on the upload's
connection and reports it queued once the upload commits. Screening reads its input through its
`ScreeningInputs` port, and the Candidate and Requisition its pages show through its `JobSubjects`
port. `HandedOffInputs` reads the consented CV, the job's Scoring model and the Tenant's AI
scoring switch in one transaction, and `HandedOffSubjects` answers from Intake's `Candidates`
port.
"""

from collections.abc import Callable, Collection, Mapping

from sqlalchemy import Connection

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import BoundCandidates
from talentflow.adapters.postgres.screening import BoundJobQueue
from talentflow.adapters.postgres.tenancy.switch import ai_scoring_enabled
from talentflow.core.intake.model import ModelChoice
from talentflow.core.intake.ports import Candidates, ScreeningRequest
from talentflow.core.screening.events import job_queued
from talentflow.core.screening.inference import Criterion, EvaluationPolicy
from talentflow.core.screening.model import ScoringModel
from talentflow.core.screening.review import JobSubject
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.telemetry import EventSink, TelemetryEvent
from talentflow.core.tenancy import JobId, RecruiterScope

_SCORING_MODEL = {ModelChoice.mock: ScoringModel.mock, ModelChoice.real: ScoringModel.real}


class BoundScreeningHandoff:
  def __init__(self, connection: Connection, events: EventSink) -> None:
    self._queue = BoundJobQueue(connection)
    self._events = events
    self._queued: TelemetryEvent | None = None

  def request(self, scope: RecruiterScope, request: ScreeningRequest) -> JobId:
    job = self._queue.enqueue(
      scope,
      pod=request.pod,
      tier=request.tier,
      candidate=request.candidate,
      requester=request.requester,
      model=_SCORING_MODEL[request.model],
    )
    self._queued = job_queued(
      scope.tenant, request.pod, job, request.candidate, request.requisition, request.tier
    )
    return job

  def committed(self) -> None:
    if self._queued is not None:
      self._events.emit(self._queued)


def hand_off_to_screening(events: EventSink) -> Callable[[Connection], BoundScreeningHandoff]:
  """The hand-off `IntakeStore` binds to each upload's connection."""
  return lambda connection: BoundScreeningHandoff(connection, events)


class HandedOffInputs:
  def __init__(self, database: Database) -> None:
    self._database = database

  def load(self, scope: RecruiterScope, job: JobId) -> ScreeningInput | None:
    with self._database.transaction(scope) as connection:
      cv = BoundCandidates(connection).consented_cv(job)
      model = BoundJobQueue(connection).scoring_model(job)
      enabled = ai_scoring_enabled(connection, scope.tenant)
    if cv is None or model is None:
      return None
    policy = EvaluationPolicy(
      cv.policy.version,
      tuple(
        Criterion(criterion.key, criterion.points, criterion.span, criterion.label)
        for criterion in cv.policy.criteria
      ),
    )
    return ScreeningInput(
      pdf=cv.pdf,
      name=cv.name,
      policy=policy,
      requisition=cv.requisition,
      tier=cv.tier,
      ai_scoring_enabled=enabled,
      model=model,
    )


class HandedOffSubjects:
  def __init__(self, candidates: Candidates) -> None:
    self._candidates = candidates

  def subjects(self, scope: RecruiterScope, jobs: Collection[JobId]) -> Mapping[JobId, JobSubject]:
    return {
      job: JobSubject(cv.candidate_name, cv.requisition_title)
      for job, cv in self._candidates.handed_off(scope, jobs).items()
    }
