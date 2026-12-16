"""Prototype routes. Every page reads `?variant=` for the frame and `?as=` for the demo account."""

from hashlib import sha1
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlencode

import jinja2
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from talentflow.adapters.http.pages import PAGE_HEADERS
from talentflow.adapters.http.prototype import data
from talentflow.core.screening.model import Band

HERE = Path(__file__).parent
STATIC = HERE / "static"
TEMPLATES = HERE / "templates"
# Read-only: only the filenames in data.SAMPLES are ever served from here.
FIXTURES = HERE.parents[4] / "tests" / "screening" / "fixtures"
VARIANTS = {
  "D": "A frame + B Evaluation",
  "A": "Rail + inspector",
  "B": "Top bar, full pages",
  "C": "Task-first board",
}
KEYS = list(VARIANTS)
DEFAULT = KEYS[0]
# D borrows A's frame; every other variant has its own.
FRAME_OF = {"D": "a", "A": "a", "B": "b", "C": "c"}
BANDS = {
  Band.strong: ("Strong", "Strong evidence"),
  Band.partial: ("Partial", "Partial: check what is missing"),
  Band.low: ("Low", "Low: needs a written reason"),
  Band.insufficient: ("Insufficient", "Insufficient: read the CV yourself"),
}
COLUMNS = (
  ("strong", "Strong"),
  ("partial", "Partial"),
  ("low", "Low"),
  ("insufficient", "Insufficient"),
  ("in_progress", "Queued and running"),
  ("triage", "Manual triage"),
)
ADMIN_SECTIONS = {
  "requisitions": "Requisitions",
  "pods": "Client Pods",
  "queue": "Screening queue",
  "accounts": "Demo accounts",
}

router = APIRouter(prefix="/prototype", include_in_schema=False)
templates = Jinja2Templates(
  env=jinja2.Environment(
    loader=jinja2.FileSystemLoader(TEMPLATES),
    autoescape=True,
    undefined=jinja2.StrictUndefined,
  )
)
# Macros imported without context see only globals, so their helpers live here.
cast(dict[str, Any], templates.env.globals).update(
  ict=data.ict, ago=data.ago, BANDS=BANDS, COLUMNS=COLUMNS, ADMIN_SECTIONS=ADMIN_SECTIONS
)


def _variant(request: Request) -> str:
  key = request.query_params.get("variant", DEFAULT).upper()
  return key if key in VARIANTS else DEFAULT


def _template(variant: str, name: str) -> str:
  """The variant's own page if it has one, else its frame's, else the shared one."""
  for folder in dict.fromkeys((variant.lower(), FRAME_OF[variant])):
    if (TEMPLATES / folder / name).is_file():
      return f"{folder}/{name}"
  return name


def _account(request: Request) -> data.Account | None:
  return data.ACCOUNTS.get(request.query_params.get("as", ""))


def _url(path: str, **params: str | None) -> str:
  query = urlencode({key: value for key, value in params.items() if value})
  return f"{path}?{query}" if query else path


def _render(
  request: Request,
  template: str,
  *,
  account: data.Account | None,
  theme: str = "",
  **context: Any,
) -> HTMLResponse:
  variant = _variant(request)
  index = KEYS.index(variant)
  kept = dict(request.query_params)

  def u(path: str, **params: str | None) -> str:
    """A prototype link that keeps the current account and variant."""
    return _url(path, **{"as": account.id if account else None, "variant": variant} | params)

  def to_variant(key: str) -> str:
    return _url(request.url.path, **(kept | {"variant": key}))

  context |= {
    "account": account,
    "tenant": account.tenant.key if account else theme,
    "v": variant,
    "variant_name": VARIANTS[variant],
    "frame": f"{FRAME_OF[variant]}/frame.html",
    "u": u,
    "path": request.url.path,
    "prev_href": to_variant(KEYS[index - 1]),
    "next_href": to_variant(KEYS[(index + 1) % len(KEYS)]),
    "accounts": data.ACCOUNT_LIST,
  }
  return templates.TemplateResponse(request, template, context, headers=PAGE_HEADERS)


def _home(account: data.Account, variant: str) -> RedirectResponse:
  return RedirectResponse(_url("/prototype/", **{"as": account.id, "variant": variant}), 303)


def _sign_in(variant: str) -> RedirectResponse:
  return RedirectResponse(_url("/prototype/sign-in", variant=variant), 303)


@router.get("/sign-in")
def sign_in(request: Request) -> Response:
  account = _account(request)
  if account is not None:
    return _home(account, _variant(request))
  variant = _variant(request)
  picked = request.query_params.get("tenant", "")
  tenant = next((t for t in data.TENANTS if t.key == picked), None)
  return _render(
    request,
    _template(variant, "sign_in.html"),
    account=None,
    theme=tenant.key if variant == "C" and tenant else "",
    tenants=data.TENANTS,
    picked=tenant,
    section="sign-in",
  )


def _screening(request: Request, account: data.Account, selected: data.Job | None) -> Response:
  variant = _variant(request)
  jobs = data.visible_jobs(account)
  if variant in ("B", "D") and selected is not None:
    return _render(request, "b/job.html", account=account, job=selected, section="screening")
  if variant == "A" and selected is None:
    selected = next((job for job in jobs if job.evaluation is not None), None)
  band_filter = request.query_params.get("band", "")
  return _render(
    request,
    _template(variant, "screening.html"),
    account=account,
    jobs=jobs,
    shown=[job for job in jobs if not band_filter or job.column == band_filter],
    band_filter=band_filter,
    selected=selected,
    section="screening",
  )


@router.get("/")
def home(request: Request) -> Response:
  account = _account(request)
  if account is None:
    return _sign_in(_variant(request))
  if not account.is_admin:
    return _screening(request, account, None)
  jobs = data.visible_jobs(account)
  return _render(
    request,
    _template(_variant(request), "admin.html"),
    account=account,
    events=data.events_for(account.tenant),
    jobs=jobs,
    triage=[job for job in jobs if job.triage_reason is not None],
    requisitions=[r for r in data.REQUISITIONS if r.tenant == account.tenant],
    pods=[p for p in data.PODS if p.tenant == account.tenant],
    section="admin",
  )


@router.get("/screening/")
def screening(request: Request) -> Response:
  account = _account(request)
  if account is None:
    return _sign_in(_variant(request))
  return _screening(request, account, None)


@router.get("/screening/jobs/{job_id}")
def job(request: Request, job_id: str) -> Response:
  account = _account(request)
  if account is None:
    return _sign_in(_variant(request))
  selected = data.visible_job(account, job_id)
  if selected is None:
    return _home(account, _variant(request))
  return _screening(request, account, selected)


@router.get("/intake")
def intake(request: Request) -> Response:
  account = _account(request)
  if account is None:
    return _sign_in(_variant(request))
  return _render(
    request,
    _template(_variant(request), "intake.html"),
    account=account,
    requisitions=data.requisitions_in_scope(account),
    samples=data.SAMPLES,
    fit=data.sample_fit(account),
    section="intake",
  )


@router.get("/samples/{name}")
def sample_pdf(name: str) -> Response:
  """A synthetic fixture CV, by allowlisted filename only."""
  if name not in data.SAMPLE_BY_FILE:
    return Response(status_code=404)
  return FileResponse(FIXTURES / name, media_type="application/pdf", filename=name)


@router.post("/intake/samples")
async def screen_sample(request: Request) -> RedirectResponse:
  """Stub for "Screen this CV": checks the fields the real upload needs, saves nothing."""
  account = _account(request)
  variant = _variant(request)
  if account is None:
    return _sign_in(variant)
  async with request.form() as form:
    fields = {
      key: form.get(key) for key in ("sample", "requisition", "consent", "confidentiality_tier")
    }
  in_scope = {r.id for r in data.requisitions_in_scope(account)}
  if fields["sample"] not in data.SAMPLE_BY_FILE or fields["requisition"] not in in_scope:
    return RedirectResponse(
      _url("/prototype/intake", **{"as": account.id, "variant": variant}), 303
    )
  if fields["consent"] != "recorded":
    return RedirectResponse(
      _url("/prototype/intake", **{"as": account.id, "variant": variant, "error": "consent"}), 303
    )
  return RedirectResponse(
    _url(
      "/prototype/intake/accepted",
      **{
        "as": account.id,
        "variant": variant,
        "sample": str(fields["sample"]),
        "requisition": str(fields["requisition"]),
        "tier": str(fields["confidentiality_tier"] or "1"),
      },
    ),
    303,
  )


@router.get("/intake/accepted")
def intake_accepted(request: Request) -> Response:
  account = _account(request)
  if account is None:
    return _sign_in(_variant(request))
  sample = data.SAMPLE_BY_FILE.get(request.query_params.get("sample", ""))
  scope = data.requisitions_in_scope(account)
  picked = request.query_params.get("requisition")
  requisition = next((r for r in scope if r.id == picked), data.sample_fit(account))
  if sample is None or requisition is None:
    return RedirectResponse(
      _url("/prototype/intake", **{"as": account.id, "variant": _variant(request)}), 303
    )
  key = sha1(f"{account.id}{sample.file}{requisition.id}".encode()).hexdigest()
  return _render(
    request,
    "intake_accepted.html",
    account=account,
    sample=sample,
    requisition=requisition,
    tier=request.query_params.get("tier", "1"),
    job_id=f"job_{key[:8]}",
    consent_at=data.NOW,
    section="intake",
  )


@router.get("/admin/{name}")
def admin_section(request: Request, name: str) -> Response:
  account = _account(request)
  if account is None:
    return _sign_in(_variant(request))
  if not account.is_admin or name not in ADMIN_SECTIONS:
    return _home(account, _variant(request))
  return _render(
    request,
    f"admin_{name}.html",
    account=account,
    jobs=data.visible_jobs(account),
    requisitions=[r for r in data.REQUISITIONS if r.tenant == account.tenant],
    pods=[p for p in data.PODS if p.tenant == account.tenant],
    tenant_accounts=[a for a in data.ACCOUNT_LIST if a.tenant == account.tenant],
    section=name,
  )


@router.get("/switch")
def switch(request: Request) -> RedirectResponse:
  """The floating bar's account select: same page as another account, or back to the picker."""
  variant = _variant(request)
  account = _account(request)
  path = request.query_params.get("path", "/prototype/")
  if account is None:
    return _sign_in(variant)
  if not path.startswith("/prototype/") or path.startswith("/prototype/sign-in"):
    path = "/prototype/"
  return RedirectResponse(_url(path, **{"as": account.id, "variant": variant}), 303)


@router.post("/stub")
async def stub(request: Request) -> RedirectResponse:
  """Every prototype form posts here: nothing is saved, the browser returns to the page."""
  async with request.form() as form:
    target = form.get("next")
  back = target if isinstance(target, str) and target.startswith("/prototype/") else "/prototype/"
  return RedirectResponse(back, 303)
