"""Recruiter Requisitions and scoped CV intake."""

import secrets
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from python_multipart.multipart import parse_options_header
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from talentflow.adapters.http.auth import CourseRecruiterAuth
from talentflow.adapters.http.course_security import course_browser, course_session
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.core.intake.model import (
  MAX_CV_BYTES,
  CandidateName,
  CvUpload,
  IntakeFailure,
  valid_operation_key,
)
from talentflow.core.screening.queue import JobStatus
from talentflow.core.tenancy import ConfidentialityTier, JobId, RecruiterScope, RequisitionId

pages = RecruiterPages(__name__, label="Intake")
PRIVATE = {"Cache-Control": "no-store"}
MAX_REQUEST_BYTES = MAX_CV_BYTES + 16_384
FIELDS = frozenset(
  {
    "csrf",
    "operation_key",
    "family_name",
    "middle_name",
    "given_name",
    "confidentiality_tier",
    "pdpa_consent_ts",
  }
)


@dataclass(frozen=True)
class CourseIntake:
  store: IntakeStore
  queue: PostgresJobQueue


def configure_intake(app: FastAPI, *, store: IntakeStore, queue: PostgresJobQueue) -> None:
  app.state.course_intake = CourseIntake(store, queue)


def _intake(request: Request) -> CourseIntake | None:
  intake = getattr(request.app.state, "course_intake", None)
  return intake if isinstance(intake, CourseIntake) else None


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  intake = _intake(request)
  session = course_session(request)
  if intake is None or session is None or not isinstance(session.scope, RecruiterScope):
    return pages.render(request, "home.html", requisitions=None)

  browser = course_browser(request)
  csrf = browser.form_nonce(request, purpose="actor_write", binding=session.sid)
  response = pages.render(
    request,
    "home.html",
    requisitions=intake.store.requisitions(session.scope),
    tiers=range(1, int(session.scope.clearance) + 1),
    new_operation_key=lambda: secrets.token_hex(16),
    csrf=csrf,
  )
  browser.set_form_cookie(response, csrf, purpose="actor_write")
  return response


class UploadFormParser(MultiPartParser):
  # Keep all unverified upload data in memory until consent and scope are checked.
  # _bounded_body caps the entire form at the memory-only spool limit.
  spool_max_size = MAX_REQUEST_BYTES
  ended = False

  def on_end(self) -> None:
    self.ended = True


async def _bounded_body(request: Request) -> AsyncGenerator[bytes]:
  size = 0
  async for chunk in request.stream():
    size += len(chunk)
    if size > MAX_REQUEST_BYTES:
      raise HTTPException(
        status.HTTP_413_CONTENT_TOO_LARGE, "CV upload is too large.", headers=PRIVATE
      )
    yield chunk


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  return values[0] if len(values) == 1 and isinstance(values[0], str) else ""


async def _upload_details(form: FormData) -> tuple[str, CvUpload]:
  if set(form) - (FIELDS | {"cv"}) or len(form.getlist("middle_name")) > 1:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid form fields.", headers=PRIVATE
    )

  try:
    consent = datetime.fromisoformat(_field(form, "pdpa_consent_ts"))
    if consent.utcoffset() is None:
      raise ValueError
    consent = consent.astimezone(UTC)
  except ValueError, OverflowError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      "Enter the recorded consent time with its time zone.",
      headers=PRIVATE,
    ) from None

  try:
    operation_key = _field(form, "operation_key")
    if not valid_operation_key(operation_key):
      raise ValueError
    tier = ConfidentialityTier(int(_field(form, "confidentiality_tier")))
    name = CandidateName(
      family=_field(form, "family_name"),
      middle=_field(form, "middle_name") or None,
      given=_field(form, "given_name"),
    )
    cv = form.get("cv")
    if not isinstance(cv, UploadFile) or cv.filename is None:
      raise ValueError
    if cv.size is not None and cv.size > MAX_CV_BYTES:
      raise HTTPException(
        status.HTTP_413_CONTENT_TOO_LARGE, "CV upload is too large.", headers=PRIVATE
      )
    content = await cv.read(MAX_CV_BYTES + 1)
    return operation_key, CvUpload(
      name=name, filename=cv.filename, content=content, tier=tier, consent_at=consent
    )
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      "Supply a PDF, valid name parts, and a Confidentiality Tier.",
      headers=PRIVATE,
    ) from None


@pages.router.post("/requisitions/{requisition}/uploads", status_code=202)
async def upload(request: Request, requisition: str, recruiter: CourseRecruiterAuth) -> Response:
  intake = _intake(request)
  if intake is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  browser = course_browser(request)
  browser.require_origin(request, purpose="actor_write")
  try:
    requisition_id = RequisitionId(requisition)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE) from None

  media_type, _ = parse_options_header(request.headers.get("content-type"))
  if media_type != b"multipart/form-data":
    raise HTTPException(
      status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Use a multipart CV upload.", headers=PRIVATE
    )

  parser = UploadFormParser(
    request.headers,
    _bounded_body(request),
    max_files=1,
    max_fields=len(FIELDS),
    max_part_size=1_024,
  )
  try:
    form = await parser.parse()
  except MultiPartException:
    raise HTTPException(
      status.HTTP_400_BAD_REQUEST, "Malformed CV upload.", headers=PRIVATE
    ) from None
  try:
    if not parser.ended:
      raise HTTPException(status.HTTP_400_BAD_REQUEST, "Malformed CV upload.", headers=PRIVATE)
    browser.require_form(
      request, _field(form, "csrf"), purpose="actor_write", binding=recruiter.sid
    )
    operation_key, cv = await _upload_details(form)
  finally:
    await form.close()

  result = await run_in_threadpool(
    intake.store.submit, recruiter.scope, recruiter.actor_id, requisition_id, operation_key, cv
  )
  if result is IntakeFailure.unavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  if result is IntakeFailure.conflict:
    raise HTTPException(status.HTTP_409_CONFLICT, headers=PRIVATE)

  status_url = str(request.app.url_path_for("intake_job_status", job_id=result.value))
  headers = PRIVATE | {"Location": status_url}
  if "text/html" in request.headers.get("accept", ""):
    state_url = request.app.url_path_for("intake_job_state", job_id=result.value)
    response = pages.render(request, "accepted.html", status_url=status_url, state_url=state_url)
    response.status_code = status.HTTP_202_ACCEPTED
    response.headers.update(headers)
    return response
  return JSONResponse(
    {"job_id": result.value, "status_url": status_url},
    status_code=status.HTTP_202_ACCEPTED,
    headers=headers,
  )


def _job(request: Request, job_id: str, recruiter: CourseRecruiterAuth) -> JobStatus:
  intake = _intake(request)
  if intake is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  try:
    requested = JobId(job_id)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE) from None
  job = intake.queue.status(recruiter.scope, requested)
  if job is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  return job


ScopedJob = Annotated[JobStatus, Depends(_job)]


@pages.router.get("/jobs/{job_id}", name="intake_job_status")
def job_status(request: Request, job: ScopedJob) -> Response:
  if "text/html" in request.headers.get("accept", ""):
    return pages.render(request, "job.html", job=job)
  return JSONResponse(
    {
      "job_id": job.id.value,
      "status": job.status,
      "attempt": job.attempt,
      "triage_reason": job.triage_reason,
    },
    headers=PRIVATE,
  )


@pages.router.get("/jobs/{job_id}/state", name="intake_job_state")
def job_state(request: Request, job: ScopedJob) -> HTMLResponse:
  return pages.render(request, "job_state.html", job=job)
