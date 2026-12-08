"""Scoped workbench, advisory Evaluation and explicit recruiter review."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import CourseRecruiterAuth
from talentflow.adapters.http.course import AUTH_HEADERS
from talentflow.adapters.http.course_security import course_browser, course_session
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.postgres.screening import PostgresScreeningReview
from talentflow.core.screening.review import (
  MAX_RATIONALE_LENGTH,
  Decision,
  ReviewFailure,
  ScreeningApprovals,
)
from talentflow.core.tenancy import JobId, RecruiterScope

pages = RecruiterPages(__name__, label="Screening")
_APPROVAL_ERRORS = {
  ReviewFailure.guest_redaction_refused: (
    "Guest redaction could not prepare this CV for sharing. Review the original CV in the "
    "authorized workspace and upload a corrected CV for approval. Your disposition was saved."
  ),
  ReviewFailure.guest_source_unavailable: (
    "The consented source CV could not be prepared for Guest Review. Check the original CV "
    "and upload a readable, consented PDF. Your disposition was saved."
  ),
}


@dataclass(frozen=True)
class _Screening:
  review: PostgresScreeningReview
  approvals: ScreeningApprovals


def configure_screening(
  app: FastAPI, store: PostgresScreeningReview, *, approvals: ScreeningApprovals
) -> None:
  app.state.course_screening = _Screening(store, approvals)


def _store(request: Request) -> _Screening | None:
  store = getattr(request.app.state, "course_screening", None)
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


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  store, session = _store(request), course_session(request)
  jobs = None
  if store is not None and session is not None and isinstance(session.scope, RecruiterScope):
    jobs = store.review.workbench(session.scope)
  return pages.render(request, "home.html", jobs=jobs)


@pages.router.get("/jobs/{job_id}", name="screening_job")
def detail(request: Request, job_id: JobPath, recruiter: CourseRecruiterAuth) -> HTMLResponse:
  return _render_detail(request, job_id, recruiter)


def _render_detail(
  request: Request,
  job_id: JobId,
  recruiter: CourseRecruiterAuth,
  *,
  approval_error: str | None = None,
) -> HTMLResponse:
  review = _required_store(request).review.detail(recruiter.scope, job_id)
  if review is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  browser = course_browser(request)
  csrf = (
    browser.form_nonce(request, purpose="actor_write", binding=recruiter.sid)
    if review.evaluation is not None
    else None
  )
  response = pages.render(
    request,
    "job.html",
    review=review,
    csrf=csrf,
    max_rationale_length=MAX_RATIONALE_LENGTH,
    approval_error=approval_error,
  )
  response.headers.update(AUTH_HEADERS)
  if approval_error is not None:
    response.status_code = status.HTTP_409_CONFLICT
  if csrf is not None:
    browser.set_form_cookie(response, csrf, purpose="actor_write")
  return response


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  if len(values) != 1 or not isinstance(values[0], str):
    raise ValueError
  return values[0]


async def _review_form(
  request: Request, session_id: str, *, edit: bool
) -> tuple[int, str, Decision | None]:
  browser = course_browser(request)
  browser.require_origin(request, purpose="actor_write")
  fields = {"csrf", "expected_revision", "rationale"}
  if edit:
    fields.add("decision")
  async with request.form(max_files=0, max_fields=len(fields), max_part_size=4096) as form:
    try:
      nonce = _field(form, "csrf")
    except ValueError:
      raise HTTPException(status.HTTP_403_FORBIDDEN, headers=AUTH_HEADERS) from None
    browser.require_form(request, nonce, purpose="actor_write", binding=session_id)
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


@pages.router.post("/jobs/{job_id}/disposition")
async def disposition(
  request: Request, job_id: JobPath, recruiter: CourseRecruiterAuth
) -> RedirectResponse:
  store = _required_store(request)
  try:
    revision, rationale, decision = await _review_form(request, recruiter.sid, edit=True)
    assert decision is not None
    outcome = await run_in_threadpool(
      store.review.save_disposition,
      recruiter.scope,
      recruiter.actor_id,
      job_id,
      revision,
      decision,
      rationale,
    )
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Choose a disposition and enter a rationale of up to 1,000 characters.",
      headers=AUTH_HEADERS,
    ) from None
  return _finish(request, job_id, outcome if isinstance(outcome, ReviewFailure) else None)


@pages.router.post("/jobs/{job_id}/approve", response_model=None)
async def approve(
  request: Request, job_id: JobPath, recruiter: CourseRecruiterAuth
) -> HTMLResponse | RedirectResponse:
  store = _required_store(request)
  try:
    revision, rationale, _ = await _review_form(request, recruiter.sid, edit=False)
    outcome = await run_in_threadpool(
      store.approvals.approve, recruiter.scope, recruiter.actor_id, job_id, revision, rationale
    )
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Select a shortlist revision and enter a rationale of up to 1,000 characters.",
      headers=AUTH_HEADERS,
    ) from None
  message = _APPROVAL_ERRORS.get(outcome) if isinstance(outcome, ReviewFailure) else None
  if message is not None:
    return await run_in_threadpool(
      _render_detail, request, job_id, recruiter, approval_error=message
    )
  return _finish(request, job_id, outcome if isinstance(outcome, ReviewFailure) else None)
