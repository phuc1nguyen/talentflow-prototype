"""Sharing pages: Shortlists and their Guest Review Links."""

from fastapi import Request
from fastapi.responses import HTMLResponse

from talentflow.adapters.http.pages import RecruiterPages

pages = RecruiterPages(__name__, label="Sharing")


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  return pages.render(request, "home.html")
