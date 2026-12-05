"""Sharing pages: Shortlists and their Guest Review Links."""

from fastapi import Request
from fastapi.responses import HTMLResponse

from talentflow.adapters.http.pages import GuestPages, RecruiterPages

pages = RecruiterPages(__name__, label="Sharing")
guest = GuestPages(__name__)


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  return pages.render(request, "home.html")


@guest.router.get("/{token}")
def review(request: Request, token: str) -> HTMLResponse:
  return guest.render(request, "review.html")
