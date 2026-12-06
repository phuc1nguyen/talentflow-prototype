"""One-time Guest Review Link exchange and packet-only continuation pages."""

import secrets

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from talentflow.adapters.http.auth import ReviewerAuth
from talentflow.adapters.http.course_security import course_browser
from talentflow.adapters.http.pages import GUEST_HEADERS, PAGE_HEADERS, GuestPages
from talentflow.adapters.http.sharing.wiring import course_sharing
from talentflow.adapters.identity.tokens import (
  GuestContinuation,
  sign_guest_session,
  verify_guest_session,
)
from talentflow.core.identity import Rejection
from talentflow.core.sharing.workflow import RedeemFailure

guest = GuestPages(__name__.rpartition(".")[0])
SESSION_COOKIE = "talentflow_guest_session"
VIEW = "/guest/sharing/view"
HEADERS = GUEST_HEADERS | PAGE_HEADERS


def _unavailable(request: Request, *, code: int = status.HTTP_404_NOT_FOUND) -> HTMLResponse:
  response = guest.render(request, "unavailable.html")
  response.status_code = code
  return response


@guest.router.get("/view")
def view(request: Request) -> HTMLResponse:
  sharing = course_sharing(request)
  token = request.cookies.get(SESSION_COOKIE)
  if sharing is None or not token:
    return _unavailable(request)
  session = verify_guest_session(sharing.guest_key, token)
  if session is Rejection.expired:
    return _unavailable(request, code=status.HTTP_410_GONE)
  if isinstance(session, Rejection):
    return _unavailable(request)

  packet = sharing.store.read_session(session.scope, session.handle)
  if packet is None:
    return _unavailable(request)
  return guest.render(request, "packet.html", candidates=packet)


@guest.router.get("/{token}")
def confirm(request: Request) -> HTMLResponse:
  # Link scanners receive the same interstitial for all invitation states.
  browser = getattr(request.app.state, "course_browser", None)
  if browser is None:
    return guest.render(request, "review.html", csrf=None)
  browser = course_browser(request)
  nonce = browser.form_nonce(request, purpose="guest_exchange")
  response = guest.render(request, "review.html", csrf=nonce)
  browser.set_form_cookie(response, nonce, purpose="guest_exchange")
  return response


async def require_confirmation(request: Request) -> None:
  try:
    browser = course_browser(request)
    browser.require_origin(request, purpose="guest_exchange")
    async with request.form(max_files=0, max_fields=1, max_part_size=512) as form:
      values = form.getlist("csrf")
      nonce = values[0] if len(values) == 1 and isinstance(values[0], str) else ""
    browser.require_form(request, nonce, purpose="guest_exchange")
  except HTTPException as error:
    raise HTTPException(error.status_code, headers=HEADERS) from None


@guest.router.post("/{token}", dependencies=[Depends(require_confirmation)])
def exchange(request: Request, reviewer: ReviewerAuth) -> RedirectResponse:
  sharing = course_sharing(request)
  if sharing is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=HEADERS)
  session = GuestContinuation(reviewer.scope, secrets.token_urlsafe(32))
  redemption = sharing.store.redeem(reviewer, session.handle)
  if redemption is RedeemFailure.expired:
    raise HTTPException(status.HTTP_410_GONE, headers=HEADERS)
  if redemption is RedeemFailure.unavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=HEADERS)

  browser = course_browser(request)
  credential = sign_guest_session(
    sharing.guest_key, session, issued_at=redemption.issued_at, expires_at=redemption.expires_at
  )
  response = RedirectResponse(VIEW, status_code=status.HTTP_303_SEE_OTHER, headers=HEADERS)
  browser.set_cookie(
    response,
    SESSION_COOKIE,
    credential,
    max_age=int((redemption.expires_at - redemption.issued_at).total_seconds()),
  )
  return response
