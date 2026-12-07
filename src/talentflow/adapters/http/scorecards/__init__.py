"""Server-rendered pages for the assigned panel and its authorized debrief."""

from collections.abc import Callable
from contextlib import suppress
from typing import Annotated, cast

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import CourseActorAuth, CourseRecruiterAuth, CourseReviewerAuth
from talentflow.adapters.http.course import AUTH_HEADERS
from talentflow.adapters.http.course_security import course_browser, course_session
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.identity.course import CourseScope, CourseSession
from talentflow.core.scorecards import (
  DEFAULT_PANEL,
  MAX_REASON_LENGTH,
  DebriefDecision,
  PanelId,
  PanelReview,
  ReviewConflict,
  ReviewUnavailable,
  RubricAnswer,
  RubricResponses,
  Scorecards,
)
from talentflow.core.tenancy import RecruiterScope, ReviewerActorScope

pages = RecruiterPages(__name__, label="Scorecards")


def configure_scorecards(app: FastAPI, store: Scorecards) -> None:
  app.state.course_scorecards = store


def _store(request: Request) -> Scorecards | None:
  return cast("Scorecards | None", getattr(request.app.state, "course_scorecards", None))


def _required_store(request: Request) -> Scorecards:
  store = _store(request)
  if store is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  return store


def _panel_path(panel_id: str) -> PanelId:
  try:
    return PanelId(panel_id)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None


PanelPath = Annotated[PanelId, Depends(_panel_path)]


def _review(
  store: Scorecards, session: CourseSession[CourseScope], panel_id: PanelId
) -> PanelReview:
  recruiter_actor = session.actor_id if isinstance(session.scope, RecruiterScope) else None
  return store.review(session.scope, panel_id, recruiter_actor=recruiter_actor)


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  store, session = _store(request), course_session(request)
  review = None
  if store is not None and session is not None:
    with suppress(ReviewUnavailable):
      review = _review(store, session, DEFAULT_PANEL)
  response = pages.render(
    request,
    "home.html",
    review=review,
    signed_in=session is not None,
    reviewer=session is not None and isinstance(session.scope, ReviewerActorScope),
  )
  if session is not None:
    response.headers.update(AUTH_HEADERS)
  return response


def _read_panel(
  request: Request, session: CourseSession[CourseScope], panel_id: PanelId
) -> PanelReview:
  try:
    return _review(_required_store(request), session, panel_id)
  except ReviewUnavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None


def _form_nonce(request: Request, session: CourseSession[CourseScope], needed: bool) -> str | None:
  if needed:
    return course_browser(request).form_nonce(request, purpose="actor_write", binding=session.sid)
  return None


def _private_page(request: Request, response: HTMLResponse, csrf: str | None) -> HTMLResponse:
  response.headers.update(AUTH_HEADERS)
  if csrf is not None:
    course_browser(request).set_form_cookie(response, csrf, purpose="actor_write")
  return response


@pages.router.get("/{panel_id}")
def panel(request: Request, panel_id: PanelPath, session: CourseActorAuth) -> HTMLResponse:
  review = _read_panel(request, session, panel_id)
  reviewer = isinstance(session.scope, ReviewerActorScope)
  own = next((item for item in review.submissions if item.actor == session.actor_id), None)
  csrf = _form_nonce(request, session, reviewer and own is None and review.revealed_at is None)
  response = pages.render(
    request,
    "panel.html",
    review=review,
    reviewer=reviewer,
    own=own,
    csrf=csrf,
    max_reason_length=MAX_REASON_LENGTH,
  )
  return _private_page(request, response, csrf)


@pages.router.get("/{panel_id}/results")
def results(request: Request, panel_id: PanelPath, session: CourseActorAuth) -> HTMLResponse:
  review = _read_panel(request, session, panel_id)
  if review.revealed_at is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  reviewer = isinstance(session.scope, ReviewerActorScope)
  csrf = _form_nonce(request, session, not reviewer and review.debrief is None)
  response = pages.render(
    request,
    "results.html",
    review=review,
    reviewer=reviewer,
    actor=session.actor_id,
    csrf=csrf,
    decisions=list(DebriefDecision),
    max_reason_length=MAX_REASON_LENGTH,
  )
  return _private_page(request, response, csrf)


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  if len(values) != 1 or not isinstance(values[0], str):
    raise ValueError
  return values[0]


async def _actor_form[T](
  request: Request, session_id: str, fields: int, parse: Callable[[FormData], T]
) -> T:
  browser = course_browser(request)
  browser.require_origin(request, purpose="actor_write")
  async with request.form(max_files=0, max_fields=fields, max_part_size=2048) as form:
    try:
      nonce = _field(form, "csrf")
    except ValueError:
      raise HTTPException(status.HTTP_403_FORBIDDEN, headers=AUTH_HEADERS) from None
    browser.require_form(request, nonce, purpose="actor_write", binding=session_id)
    return parse(form)


def _answers(form: FormData) -> tuple[int, RubricResponses]:
  revision = _field(form, "rubric_revision")
  if not revision.isascii() or not revision.isdecimal() or len(revision) > 10:
    raise ValueError

  def answer(key: str) -> RubricAnswer:
    rating = _field(form, f"{key}_rating")
    if rating not in ("1", "2", "3", "4", "5"):
      raise ValueError
    return RubricAnswer(int(rating), _field(form, f"{key}_reason"))

  return int(revision), RubricResponses(evidence=answer("evidence"), risk=answer("risk"))


def _debrief_fields(form: FormData) -> tuple[DebriefDecision, str]:
  return DebriefDecision(_field(form, "decision")), _field(form, "reason")


@pages.router.post("/{panel_id}/submit")
async def submit(
  request: Request, panel_id: PanelPath, session: CourseReviewerAuth
) -> RedirectResponse:
  store = _required_store(request)
  try:
    revision, responses = await _actor_form(request, session.sid, 6, _answers)
    await run_in_threadpool(store.submit, session.scope, panel_id, revision, responses)
  except ReviewUnavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None
  except ReviewConflict:
    raise HTTPException(
      status.HTTP_409_CONFLICT, detail="This scorecard cannot be changed.", headers=AUTH_HEADERS
    ) from None
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Choose a rating and enter a brief reason for each criterion.",
      headers=AUTH_HEADERS,
    ) from None
  return RedirectResponse(
    f"/scorecards/{panel_id.value}", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS
  )


@pages.router.post("/{panel_id}/debrief")
async def debrief(
  request: Request, panel_id: PanelPath, session: CourseRecruiterAuth
) -> RedirectResponse:
  store = _required_store(request)
  try:
    decision, reason = await _actor_form(request, session.sid, 3, _debrief_fields)
    await run_in_threadpool(
      store.save_debrief, session.scope, panel_id, session.actor_id, decision, reason
    )
  except ReviewUnavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None
  except ReviewConflict:
    raise HTTPException(
      status.HTTP_409_CONFLICT, detail="This debrief cannot be changed.", headers=AUTH_HEADERS
    ) from None
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Choose a decision and enter a brief reason.",
      headers=AUTH_HEADERS,
    ) from None
  return RedirectResponse(
    f"/scorecards/{panel_id.value}/results",
    status_code=status.HTTP_303_SEE_OTHER,
    headers=AUTH_HEADERS,
  )
