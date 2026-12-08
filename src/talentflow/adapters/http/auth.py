"""Who is asking: the dependencies a page handler declares to get a verified Recruiter or Reviewer.

A recruiter request carries its token in `Authorization: Bearer`; a Guest Review Link carries it
in the URL path, `/guest/<module>/{token}`. A refused recruiter token gets 401. A refused guest
token gets 410 when the link expired and 404 for every other reason, with one body, so a forged
or tampered link learns nothing. Revocation is sharing's check, not this one. The reason is
logged; the token never is.

    @pages.router.get("/candidates")
    def candidates(request: Request, recruiter: RecruiterAuth) -> HTMLResponse: ...

    @guest.router.get("/{token}")
    def review(request: Request, reviewer: ReviewerAuth) -> HTMLResponse: ...
"""

import logging
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from talentflow.adapters.http.course_security import course_session
from talentflow.adapters.http.pages import GUEST_HEADERS
from talentflow.adapters.identity.course import CourseScope, CourseSession
from talentflow.core.identity import Rejection, Reviewer, TokenVerifier
from talentflow.core.tenancy import RecruiterScope, ReviewerActorScope

logger = logging.getLogger(__name__)


class RefuseAllTokens:
  def recruiter(self, token: str) -> RecruiterScope | Rejection:
    return Rejection.unknown_key

  def reviewer(self, token: str) -> Reviewer | Rejection:
    return Rejection.unknown_key


def verifier(request: Request) -> TokenVerifier:
  tokens: TokenVerifier = request.app.state.tokens
  return tokens


def recruiter(
  request: Request, authorization: Annotated[str | None, Header()] = None
) -> RecruiterScope:
  scheme, _, token = (authorization or "").partition(" ")
  outcome = (
    verifier(request).recruiter(token) if scheme.lower() == "bearer" else Rejection.malformed
  )
  match outcome:
    case RecruiterScope():
      return outcome
    case Rejection():
      logger.info("Refused a recruiter token: %s", outcome)
      raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})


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


RecruiterAuth = Annotated[RecruiterScope, Depends(recruiter)]
ReviewerAuth = Annotated[Reviewer, Depends(reviewer)]


def course_actor(request: Request) -> CourseSession[CourseScope]:
  session = course_session(request)
  if session is None:
    raise HTTPException(status.HTTP_401_UNAUTHORIZED)
  return session


def course_recruiter(
  session: Annotated[CourseSession[CourseScope], Depends(course_actor)],
) -> CourseSession[RecruiterScope]:
  if not isinstance(session.scope, RecruiterScope):
    raise HTTPException(status.HTTP_403_FORBIDDEN)
  return CourseSession(session.actor_id, session.scope, session.sid)


def course_reviewer(
  session: Annotated[CourseSession[CourseScope], Depends(course_actor)],
) -> CourseSession[ReviewerActorScope]:
  if not isinstance(session.scope, ReviewerActorScope):
    raise HTTPException(status.HTTP_403_FORBIDDEN)
  return CourseSession(session.actor_id, session.scope, session.sid)


CourseActorAuth = Annotated[CourseSession[CourseScope], Depends(course_actor)]
CourseRecruiterAuth = Annotated[CourseSession[RecruiterScope], Depends(course_recruiter)]
CourseReviewerAuth = Annotated[CourseSession[ReviewerActorScope], Depends(course_reviewer)]
