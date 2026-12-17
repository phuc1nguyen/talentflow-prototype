"""The Admin's Tenant page: which Tenant the Admin runs."""

from fastapi import Request
from fastapi.responses import HTMLResponse

from talentflow.adapters.http.auth import AdminAuth
from talentflow.adapters.http.pages import AdminPages

admin_pages = AdminPages(__name__, label="Tenant")


@admin_pages.router.get("/")
def home(request: Request, admin: AdminAuth) -> HTMLResponse:
  return admin_pages.render(request, "home.html")
