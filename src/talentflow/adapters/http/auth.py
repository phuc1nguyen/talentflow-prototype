"""Who is asking: the dependencies a page handler declares to get a verified Recruiter or Reviewer.

A recruiter request carries its token in `Authorization: Bearer`, or in the cookie that the
sign-in page sets; both are verified the same way. A Guest Review Link carries its token in the
URL path, `/guest/<module>/{token}`. A refused recruiter token gets 401. A refused guest token gets
410 when the link expired and 404 for every other reason, with one body, so a forged or tampered
link learns nothing. Revocation is sharing's check, not this one. The reason is logged; the token
never is.

    @pages.router.get("/candidates")
    def candidates(request: Request, recruiter: RecruiterAuth) -> HTMLResponse: ...

    @guest.router.get("/{token}")
    def review(request: Request, reviewer: ReviewerAuth) -> HTMLResponse: ...
"""

import logging
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, Response, status

from talentflow.adapters.http.pages import GUEST_HEADERS
from talentflow.core.identity import Recruiter, Rejection, Reviewer, TokenVerifier

logger = logging.getLogger(__name__)

RECRUITER_COOKIE = "talentflow_recruiter"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class RefuseAllTokens:
  def recruiter(self, token: str) -> Recruiter | Rejection:
    return Rejection.unknown_key

  def reviewer(self, token: str) -> Reviewer | Rejection:
    return Rejection.unknown_key


def verifier(request: Request) -> TokenVerifier:
  tokens: TokenVerifier = request.app.state.tokens
  return tokens


def require_same_origin(request: Request, *, allow_opaque: bool = False) -> None:
  """Refuse a state-changing browser request that another origin started.

  SameSite=Strict keeps cookies off cross-site requests; this also refuses a sibling origin on the
  same site. `allow_opaque` accepts the `null` Origin that a `no-referrer` page sends.
  """
  if request.method in SAFE_METHODS:
    return
  origins = request.headers.getlist("origin")
  sites = request.headers.getlist("sec-fetch-site")
  own = f"{request.url.scheme}://{request.url.netloc}"
  if origins == [own] and sites in ([], ["same-origin"]):
    return
  if allow_opaque and origins == ["null"] and sites == ["same-origin"]:
    return
  raise HTTPException(status.HTTP_403_FORBIDDEN)


def set_browser_cookie(
  request: Request, response: Response, key: str, value: str, *, max_age: int | None = None
) -> None:
  """HttpOnly and SameSite=Strict always; Secure everywhere but a loopback host."""
  response.set_cookie(
    key,
    value,
    max_age=max_age,
    httponly=True,
    samesite="strict",
    secure=request.url.hostname not in LOOPBACK_HOSTS,
  )


def _verify_recruiter(request: Request, authorization: str | None) -> Recruiter | Rejection:
  if authorization is not None:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
      return Rejection.malformed
    return verifier(request).recruiter(token)
  token = request.cookies.get(RECRUITER_COOKIE)
  if not token:
    return Rejection.malformed
  require_same_origin(request)
  return verifier(request).recruiter(token)


def recruiter(request: Request, authorization: Annotated[str | None, Header()] = None) -> Recruiter:
  outcome = _verify_recruiter(request, authorization)
  match outcome:
    case Recruiter():
      request.state.recruiter = outcome
      return outcome
    case Rejection():
      logger.info("Refused a recruiter token: %s", outcome)
      raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})


def signed_in_recruiter(
  request: Request, authorization: Annotated[str | None, Header()] = None
) -> Recruiter | None:
  """For a page that also renders for a visitor who has not signed in."""
  outcome = _verify_recruiter(request, authorization)
  if isinstance(outcome, Rejection):
    return None
  request.state.recruiter = outcome
  return outcome


def reviewer(request: Request, token: str) -> Reviewer:
  """`token` is the guest route's path parameter."""
  outcome = verifier(request).reviewer(token)
  match outcome:
    case Reviewer():
      return outcome
    case Rejection.expired:
      logger.info("Refused a guest token: %s", outcome)
      raise HTTPException(status.HTTP_410_GONE, headers=GUEST_HEADERS)
    case Rejection():
      logger.info("Refused a guest token: %s", outcome)
      raise HTTPException(status.HTTP_404_NOT_FOUND, headers=GUEST_HEADERS)


RecruiterAuth = Annotated[Recruiter, Depends(recruiter)]
SignedInRecruiter = Annotated[Recruiter | None, Depends(signed_in_recruiter)]
ReviewerAuth = Annotated[Reviewer, Depends(reviewer)]
