"""Recruiter pages for releasing approved Shortlists and managing their Guest Review Links."""

import secrets

from fastapi import HTTPException, Request, status
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import CourseRecruiterAuth
from talentflow.adapters.http.course_security import course_browser, course_session
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.http.sharing.guest_review import guest as guest
from talentflow.adapters.http.sharing.wiring import CourseSharing, course_sharing
from talentflow.adapters.http.sharing.wiring import configure_sharing as configure_sharing
from talentflow.adapters.identity.course import CourseSession
from talentflow.adapters.identity.tokens import sign_guest
from talentflow.core.sharing.workflow import ChangeFailure, SharingAction
from talentflow.core.tenancy import (
  GuestReviewLinkId,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
)

pages = RecruiterPages(__name__, label="Sharing")
NOTICES: dict[SharingAction, str] = {
  "publish": "Shortlist published.",
  "reissue": "New Guest Review Link issued.",
  "replace": "Replacement revision published.",
  "withdraw": "Shortlist withdrawn.",
  "revoke": "Guest Review Link revoked.",
}


def _render_home(
  request: Request,
  sharing: CourseSharing,
  recruiter: CourseSession[RecruiterScope],
  *,
  notice: str | None = None,
  invitation: str | None = None,
) -> HTMLResponse:
  browser = course_browser(request)
  csrf = browser.form_nonce(request, purpose="actor_write", binding=recruiter.sid)
  publications = sharing.store.list_publications(recruiter.scope)
  response = pages.render(
    request,
    "home.html",
    revisions=sharing.shortlists.list_available(recruiter.scope),
    publications=publications,
    published={(item.source, item.revision) for item in publications},
    current={item.source: item for item in publications if item.status != "replaced"},
    new_operation_key=lambda: secrets.token_hex(16),
    csrf=csrf,
    invitation=invitation,
    notice=notice,
  )
  browser.set_form_cookie(response, csrf, purpose="actor_write")
  return response


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  sharing = course_sharing(request)
  session = course_session(request)
  if sharing is not None and session is not None and isinstance(session.scope, RecruiterScope):
    recruiter = CourseSession(session.actor_id, session.scope, session.sid)
    return _render_home(request, sharing, recruiter)
  return pages.render(request, "home.html", revisions=None)


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  return values[0] if len(values) == 1 and isinstance(values[0], str) else ""


@pages.router.post("/{action}")
async def change(request: Request, action: str, recruiter: CourseRecruiterAuth) -> HTMLResponse:
  sharing = course_sharing(request)
  if sharing is None or action not in NOTICES:
    raise HTTPException(status.HTTP_404_NOT_FOUND)
  browser = course_browser(request)
  browser.require_origin(request, purpose="actor_write")
  async with request.form(max_files=0, max_fields=6, max_part_size=512) as form:
    browser.require_form(
      request, _field(form, "csrf"), purpose="actor_write", binding=recruiter.sid
    )
    try:
      operation_key = _field(form, "operation_key")
      if len(operation_key) != 32 or any(c not in "0123456789abcdef" for c in operation_key):
        raise ValueError
      source = SourceShortlistId(_field(form, "source"))
      revision_text = _field(form, "revision")
      if not (revision_text.isascii() and revision_text.isdecimal() and len(revision_text) <= 10):
        raise ValueError
      revision = int(revision_text)
      if not 0 < revision <= 2_147_483_647:
        raise ValueError
      prior = ShortlistId(_field(form, "prior_publication")) if action != "publish" else None
      grant = GuestReviewLinkId(_field(form, "grant")) if action == "revoke" else None
    except ValueError:
      raise HTTPException(status.HTTP_404_NOT_FOUND) from None

  result = await run_in_threadpool(
    sharing.store.change,
    recruiter.scope,
    recruiter.actor_id,
    action,
    source,
    revision,
    operation_key,
    prior_publication=prior,
    grant=grant,
  )
  if result is ChangeFailure.conflict:
    raise HTTPException(status.HTTP_409_CONFLICT)
  if result is ChangeFailure.unavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND)

  invitation = None
  if result.show_invite:
    token = sign_guest(
      sharing.guest_key,
      result.grant,
      ShortlistScope(recruiter.scope.tenant, result.publication),
      issued_at=result.issued_at,
      lifetime=result.expires_at - result.issued_at,
    )
    invitation = f"{browser.origin}/guest/sharing/{token}"
  return await run_in_threadpool(
    _render_home, request, sharing, recruiter, notice=NOTICES[action], invitation=invitation
  )
