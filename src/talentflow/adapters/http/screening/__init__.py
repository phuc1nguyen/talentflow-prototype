"""Scoped workbench, advisory Evaluation and explicit recruiter review, and the Tenant's queue with
Retry for its Admin."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import AdminAuth, RecruiterAuth, SignedInRecruiter
from talentflow.adapters.http.pages import AUTH_HEADERS, AdminPages, RecruiterPages
from talentflow.adapters.http.screening.evidence import evidence_view
from talentflow.adapters.http.tenancy import ai_scoring_off
from talentflow.adapters.postgres.screening import PostgresJobQueue, PostgresScreeningReview
from talentflow.core.identity import Recruiter
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import JobState, TenantQueue, TriageReason
from talentflow.core.screening.review import (
  MAX_RATIONALE_LENGTH,
  MIN_REASONED_RATIONALE_LENGTH,
  REASONED_BANDS,
  Decision,
  JobSubjects,
  JobSummary,
  RationaleTooShort,
  ReviewFailure,
  ScreeningApprovals,
)
from talentflow.core.tenancy import JobId

pages = RecruiterPages(__name__, label="Screening")
admin_pages = AdminPages(__name__, label="Queue")
_RELEASE_REFUSED = (
  "This CV could not be prepared for Guest Review. Review the original CV in the authorized "
  "workspace and upload a corrected CV for approval. Your disposition was saved."
)


@dataclass(frozen=True)
class _Screening:
  review: PostgresScreeningReview
  approvals: ScreeningApprovals
  queue: PostgresJobQueue
  subjects: JobSubjects
  tenant_queue: TenantQueue


def configure_screening(
  app: FastAPI,
  store: PostgresScreeningReview,
  *,
  approvals: ScreeningApprovals,
  queue: PostgresJobQueue,
  subjects: JobSubjects,
  tenant_queue: TenantQueue,
) -> None:
  app.state.screening = _Screening(store, approvals, queue, subjects, tenant_queue)


def _store(request: Request) -> _Screening | None:
  store = getattr(request.app.state, "screening", None)
  return store if isinstance(store, _Screening) else None


def _required_store(request: Request) -> _Screening:
  store = _store(request)
  if store is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  return store


def _job_path(job_id: str) -> JobId:
  try:
    return JobId(job_id)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None


JobPath = Annotated[JobId, Depends(_job_path)]


_STATE_FILTERS = (JobState.queued, JobState.running, JobState.triage)


def _shown(job: JobSummary, band: Band | None, state: JobState | None) -> bool:
  return (band is None or job.band is band) and (state is None or job.record.job.status is state)


@pages.router.get("/")
def home(
  request: Request,
  recruiter: SignedInRecruiter,
  band: Band | None = None,
  state: JobState | None = None,
) -> HTMLResponse:
  store = _store(request)
  jobs = subjects = None
  if store is not None and recruiter is not None:
    jobs = store.review.workbench(recruiter.scope)
    subjects = store.subjects.subjects(recruiter.scope, [job.record.job.id for job in jobs])
  return pages.render(
    request,
    "home.html",
    jobs=jobs,
    subjects=subjects,
    shown=[job for job in jobs or () if _shown(job, band, state)],
    band_filter=band,
    state_filter=state,
    bands=tuple(Band),
    states=_STATE_FILTERS,
    ai_scoring_off=ai_scoring_off(request, recruiter.scope if recruiter else None),
  )


@pages.router.get("/jobs/{job_id}", name="screening_job")
def detail(request: Request, job_id: JobPath, recruiter: RecruiterAuth) -> HTMLResponse:
  return _render_detail(request, job_id, recruiter)


@pages.router.get("/jobs/{job_id}/status", name="screening_job_status")
def job_status(request: Request, job_id: JobPath, recruiter: RecruiterAuth) -> Response:
  job = _required_store(request).queue.status(recruiter.scope, job_id)
  if job is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  if "text/html" in request.headers.get("accept", ""):
    response = pages.render(request, "status.html", job=job)
    response.headers.update(AUTH_HEADERS)
    return response
  return JSONResponse(
    {
      "job_id": job.id.value,
      "status": job.status,
      "attempt": job.attempt,
      "triage_reason": job.triage_reason,
    },
    headers=AUTH_HEADERS,
  )


def _render_detail(
  request: Request,
  job_id: JobId,
  recruiter: Recruiter,
  *,
  approval_error: str | None = None,
  disposition_error: str | None = None,
  rationale: str = "",
  decision: Decision | None = None,
) -> HTMLResponse:
  store = _required_store(request)
  review = store.review.detail(recruiter.scope, job_id)
  if review is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  response = pages.render(
    request,
    "job.html",
    review=review,
    subject=store.subjects.subjects(recruiter.scope, [job_id]).get(job_id),
    evidence=evidence_view(review.evaluation) if review.evaluation is not None else None,
    reasoned=review.evaluation is not None and review.evaluation.band in REASONED_BANDS,
    max_rationale_length=MAX_RATIONALE_LENGTH,
    min_reasoned_rationale_length=MIN_REASONED_RATIONALE_LENGTH,
    approval_error=approval_error,
    disposition_error=disposition_error,
    rationale=rationale,
    decision=decision,
  )
  if approval_error is not None:
    response.status_code = status.HTTP_409_CONFLICT
  if disposition_error is not None:
    response.status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
  return response


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  if len(values) != 1 or not isinstance(values[0], str):
    raise ValueError
  return values[0]


async def _review_form(request: Request, *, edit: bool) -> tuple[int, str, Decision | None]:
  fields = {"expected_revision", "rationale"}
  if edit:
    fields.add("decision")
  async with request.form(max_files=0, max_fields=len(fields), max_part_size=4096) as form:
    if set(form) != fields:
      raise ValueError
    value = _field(form, "expected_revision")
    if len(value) > 10 or not value.isascii() or not value.isdecimal():
      raise ValueError
    revision = int(value)
    if revision > 2**31 - 1 - int(edit) or (not edit and revision == 0):
      raise ValueError
    decision = Decision(_field(form, "decision")) if edit else None
    return revision, _field(form, "rationale"), decision


def _finish(request: Request, job_id: JobId, failure: ReviewFailure | None) -> RedirectResponse:
  if failure is ReviewFailure.unavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  if failure is ReviewFailure.conflict:
    raise HTTPException(
      status.HTTP_409_CONFLICT,
      detail="The revision could not be saved. Reopen the job and check the current disposition.",
      headers=AUTH_HEADERS,
    )
  return RedirectResponse(
    request.app.url_path_for("screening_job", job_id=job_id.value),
    status_code=status.HTTP_303_SEE_OTHER,
    headers=AUTH_HEADERS,
  )


@pages.router.post("/jobs/{job_id}/disposition", response_model=None)
async def disposition(
  request: Request, job_id: JobPath, recruiter: RecruiterAuth
) -> HTMLResponse | RedirectResponse:
  store = _required_store(request)
  invalid = HTTPException(
    status.HTTP_422_UNPROCESSABLE_CONTENT,
    detail="Choose a disposition and enter a rationale of up to 1,000 characters.",
    headers=AUTH_HEADERS,
  )
  try:
    revision, rationale, decision = await _review_form(request, edit=True)
  except ValueError:
    raise invalid from None
  assert decision is not None
  try:
    outcome = await run_in_threadpool(
      store.review.save_disposition,
      recruiter.scope,
      recruiter.actor,
      job_id,
      revision,
      decision,
      rationale,
    )
  except RationaleTooShort as refused:
    return await run_in_threadpool(
      _render_detail,
      request,
      job_id,
      recruiter,
      disposition_error=str(refused),
      rationale=rationale,
      decision=decision,
    )
  except ValueError:
    raise invalid from None
  return _finish(request, job_id, outcome if isinstance(outcome, ReviewFailure) else None)


@pages.router.post("/jobs/{job_id}/approve", response_model=None)
async def approve(
  request: Request, job_id: JobPath, recruiter: RecruiterAuth
) -> HTMLResponse | RedirectResponse:
  store = _required_store(request)
  try:
    revision, rationale, _ = await _review_form(request, edit=False)
    outcome = await run_in_threadpool(
      store.approvals.approve, recruiter.scope, recruiter.actor, job_id, revision, rationale
    )
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Select a shortlist revision and enter a rationale of up to 1,000 characters.",
      headers=AUTH_HEADERS,
    ) from None
  if outcome is ReviewFailure.release_refused:
    return await run_in_threadpool(
      _render_detail, request, job_id, recruiter, approval_error=_RELEASE_REFUSED
    )
  return _finish(request, job_id, outcome if isinstance(outcome, ReviewFailure) else None)


@admin_pages.router.get("/", name="screening_admin_queue")
def admin_queue(request: Request, admin: AdminAuth) -> HTMLResponse:
  store = _store(request)
  return admin_pages.render(
    request,
    "home.html",
    jobs=store.tenant_queue.jobs(admin.scope) if store is not None else None,
    ai_scoring_off=ai_scoring_off(request, admin.scope),
    ai_disabled=TriageReason.ai_disabled,
  )


@admin_pages.router.post("/jobs/{job_id}/retry")
async def retry(request: Request, job_id: JobPath, admin: AdminAuth) -> RedirectResponse:
  retried = await run_in_threadpool(
    _required_store(request).tenant_queue.retry, admin.scope, admin.actor, job_id
  )
  if retried is None:
    raise HTTPException(
      status.HTTP_409_CONFLICT,
      detail="Only a job in manual triage for a retryable reason can be retried.",
      headers=AUTH_HEADERS,
    )
  return RedirectResponse(
    request.app.url_path_for("screening_admin_queue"),
    status_code=status.HTTP_303_SEE_OTHER,
    headers=AUTH_HEADERS,
  )
