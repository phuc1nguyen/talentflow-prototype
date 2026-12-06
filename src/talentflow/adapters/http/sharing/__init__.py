"""Sharing pages: Shortlists and their Guest Review Links."""

from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from talentflow.adapters.http.course_security import course_session
from talentflow.adapters.http.pages import GuestPages, RecruiterPages
from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.postgres.sharing import SharingStore
from talentflow.core.sharing.projection import ApprovedShortlists
from talentflow.core.tenancy import RecruiterScope

pages = RecruiterPages(__name__, label="Sharing")
guest = GuestPages(__name__)


@dataclass(frozen=True)
class CourseSharing:
  shortlists: ApprovedShortlists
  store: SharingStore
  guest_key: SigningKey


def configure_sharing(
  app: FastAPI, *, shortlists: ApprovedShortlists, store: SharingStore, guest_key: SigningKey
) -> None:
  app.state.course_sharing = CourseSharing(shortlists, store, guest_key)


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  sharing = getattr(request.app.state, "course_sharing", None)
  session = course_session(request)
  if (
    isinstance(sharing, CourseSharing)
    and session is not None
    and isinstance(session.scope, RecruiterScope)
  ):
    return pages.render(
      request, "home.html", revisions=sharing.shortlists.list_available(session.scope)
    )
  return pages.render(request, "home.html", revisions=None)


@guest.router.get("/{token}")
def review(request: Request, token: str) -> HTMLResponse:
  return guest.render(request, "review.html")
