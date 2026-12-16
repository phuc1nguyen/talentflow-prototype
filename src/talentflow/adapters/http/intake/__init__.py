"""Recruiter Requisitions and scoped CV intake, from an upload or a listed sample CV."""

import secrets
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from python_multipart.multipart import parse_options_header
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from talentflow.adapters.http.auth import RecruiterAuth, SignedInRecruiter
from talentflow.adapters.http.intake.samples import SAMPLES
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.core.identity import Recruiter
from talentflow.core.intake.model import (
  MAX_CV_BYTES,
  CandidateName,
  CvUpload,
  IntakeFailure,
  valid_operation_key,
)
from talentflow.core.tenancy import ConfidentialityTier, RequisitionId

pages = RecruiterPages(__name__, label="Intake")
PRIVATE = {"Cache-Control": "no-store"}
MAX_REQUEST_BYTES = MAX_CV_BYTES + 16_384
FIELDS = frozenset(
  {
    "operation_key",
    "family_name",
    "middle_name",
    "given_name",
    "confidentiality_tier",
    "pdpa_consent_ts",
  }
)
# The Intake page's upload form names the Requisition in a field and records consent with a
# checkbox, stamped with the server's time as a Sample CV is.
PAGE_FIELDS = FIELDS - {"pdpa_consent_ts"} | {"requisition", "pdpa_consent"}


@dataclass(frozen=True)
class _Intake:
  store: IntakeStore
  real_model: bool


def configure_intake(app: FastAPI, *, store: IntakeStore, real_model: bool = False) -> None:
  """`real_model` says the worker sends Tiers 1 and 2 to a real model, not the mock."""
  app.state.intake = _Intake(store, real_model)


def _intake(request: Request) -> _Intake | None:
  intake = getattr(request.app.state, "intake", None)
  return intake if isinstance(intake, _Intake) else None


SAMPLE_FIELDS = frozenset(
  {"operation_key", "requisition", "confidentiality_tier", "pdpa_consent", "sample"}
)


def _home(
  request: Request, intake: _Intake, recruiter: Recruiter, error: str | None = None
) -> HTMLResponse:
  return pages.render(
    request,
    "home.html",
    requisitions=intake.store.requisitions(recruiter.scope),
    tiers=range(1, int(recruiter.scope.clearance) + 1),
    operation_key=secrets.token_hex(16),
    upload_key=secrets.token_hex(16),
    samples=SAMPLES.values(),
    real_model=intake.real_model,
    error=error,
  )


@pages.router.get("/")
def home(request: Request, recruiter: SignedInRecruiter) -> HTMLResponse:
  intake = _intake(request)
  if intake is None or recruiter is None:
    return pages.render(request, "home.html", requisitions=None)
  return _home(request, intake, recruiter)


@pages.router.get("/samples/{filename}")
def sample_pdf(filename: str, recruiter: RecruiterAuth) -> Response:
  sample = SAMPLES.get(filename)
  if sample is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  return Response(
    sample.content(),
    media_type="application/pdf",
    headers=PRIVATE | {"Content-Disposition": f'attachment; filename="{sample.filename}"'},
  )


@pages.router.post("/samples", status_code=202)
async def screen_sample(request: Request, recruiter: RecruiterAuth) -> Response:
  intake = _intake(request)
  if intake is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  form = await request.form(max_files=0, max_fields=len(SAMPLE_FIELDS))
  try:
    sample = SAMPLES.get(_field(form, "sample"))
    operation_key = _field(form, "operation_key")
    if (
      frozenset(form) != SAMPLE_FIELDS
      or sample is None
      or _field(form, "pdpa_consent") != "recorded"
      or not valid_operation_key(operation_key)
    ):
      raise ValueError
    requisition = RequisitionId(_field(form, "requisition"))
    tier = ConfidentialityTier(int(_field(form, "confidentiality_tier")))
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      "Pick a listed sample, a Requisition and a Confidentiality Tier, and record consent.",
      headers=PRIVATE,
    ) from None
  finally:
    await form.close()

  cv = CvUpload(
    name=sample.name,
    filename=sample.filename,
    content=sample.content(),
    tier=tier,
    consent_at=datetime.now(UTC),
    consent_stamped=True,
  )
  return await _admit(request, intake, recruiter, requisition, operation_key, cv)


_FAILURES = {
  IntakeFailure.unavailable: (
    status.HTTP_404_NOT_FOUND,
    "That Requisition or CV is outside your scope.",
  ),
  IntakeFailure.conflict: (
    status.HTTP_409_CONFLICT,
    "This CV is already held with another Confidentiality Tier or name, or this form was"
    " already sent. Pick the tier the CV was first screened with.",
  ),
}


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


def _consent(form: FormData, *, stamped: bool) -> datetime:
  if stamped:
    if _field(form, "pdpa_consent") != "recorded":
      raise HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT, "Record the Candidate's consent.", headers=PRIVATE
      )
    return datetime.now(UTC)
  try:
    consent = datetime.fromisoformat(_field(form, "pdpa_consent_ts"))
    if consent.utcoffset() is None:
      raise ValueError
    return consent.astimezone(UTC)
  except ValueError, OverflowError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      "Enter the recorded consent time with its time zone.",
      headers=PRIVATE,
    ) from None


async def _upload_details(form: FormData, *, stamped: bool = False) -> tuple[str, CvUpload]:
  """`stamped` is the page form: a consent checkbox, recorded as the server's time."""
  allowed = PAGE_FIELDS if stamped else FIELDS
  if set(form) - (allowed | {"cv"}) or len(form.getlist("middle_name")) > 1:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid form fields.", headers=PRIVATE
    )
  consent = _consent(form, stamped=stamped)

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
      name=name,
      filename=cv.filename,
      content=content,
      tier=tier,
      consent_at=consent,
      consent_stamped=stamped,
    )
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      "Supply a PDF, valid name parts, and a Confidentiality Tier.",
      headers=PRIVATE,
    ) from None


async def _parse_upload(request: Request, *, stamped: bool) -> tuple[FormData, str, CvUpload]:
  media_type, _ = parse_options_header(request.headers.get("content-type"))
  if media_type != b"multipart/form-data":
    raise HTTPException(
      status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Use a multipart CV upload.", headers=PRIVATE
    )

  parser = UploadFormParser(
    request.headers,
    _bounded_body(request),
    max_files=1,
    max_fields=len(PAGE_FIELDS if stamped else FIELDS),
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
    operation_key, cv = await _upload_details(form, stamped=stamped)
  finally:
    await form.close()
  return form, operation_key, cv


@pages.router.post("/requisitions/{requisition}/uploads", status_code=202)
async def upload(request: Request, requisition: str, recruiter: RecruiterAuth) -> Response:
  intake = _intake(request)
  if intake is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  try:
    requisition_id = RequisitionId(requisition)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE) from None
  _, operation_key, cv = await _parse_upload(request, stamped=False)
  return await _admit(request, intake, recruiter, requisition_id, operation_key, cv)


@pages.router.post("/uploads", status_code=202)
async def upload_from_page(request: Request, recruiter: RecruiterAuth) -> Response:
  """The Intake page's form: the Requisition is a field, and consent a checkbox."""
  intake = _intake(request)
  if intake is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE)
  form, operation_key, cv = await _parse_upload(request, stamped=True)
  try:
    requisition = RequisitionId(_field(form, "requisition"))
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=PRIVATE) from None
  return await _admit(request, intake, recruiter, requisition, operation_key, cv)


async def _admit(
  request: Request,
  intake: _Intake,
  recruiter: Recruiter,
  requisition: RequisitionId,
  operation_key: str,
  cv: CvUpload,
) -> Response:
  result = await run_in_threadpool(
    intake.store.submit, recruiter.scope, recruiter.actor, requisition, operation_key, cv
  )
  html = "text/html" in request.headers.get("accept", "")
  if isinstance(result, IntakeFailure):
    failure = _FAILURES[result]
    if not html:
      raise HTTPException(failure[0], headers=PRIVATE)
    response = _home(request, intake, recruiter, error=failure[1])
    response.status_code = failure[0]
    return response

  status_url = str(request.app.url_path_for("screening_job_status", job_id=result.value))
  headers = PRIVATE | {"Location": status_url}
  if html:
    response = pages.render(request, "accepted.html", status_url=status_url)
    response.status_code = status.HTTP_202_ACCEPTED
    response.headers.update(headers)
    return response
  return JSONResponse(
    {"job_id": result.value, "status_url": status_url},
    status_code=status.HTTP_202_ACCEPTED,
    headers=headers,
  )
