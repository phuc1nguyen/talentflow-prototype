"""Pages, checked against the modules found by walking `talentflow.adapters.http`."""

import re
from datetime import UTC, datetime, timedelta, timezone

import jinja2
import pytest
from fastapi.testclient import TestClient
from jinja2 import meta
from support import ACTORS

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.pages import (
  HERE,
  STATIC,
  GuestPages,
  NavItem,
  Pages,
  RecruiterPages,
  discover,
  nav,
)
from talentflow.core.identity import Recruiter, Rejection, Reviewer
from talentflow.core.tenancy import RecruiterScope

client = TestClient(create_app())
GUEST_REVIEW = "/guest/sharing/a-guest-review-link-token"
RAIL = '<nav class="rail-nav" aria-label="Modules">'
ESCAPE_HATCHES = {
  "*.html": re.compile(r"\|\s*safe\b|\{%-?\s*autoescape\s+(false|off)\b"),
  "*.py": re.compile(r"\bMarkup\(|markupsafe"),
}
TEMPLATES = [
  pytest.param(pages, name, id=f"{pages.router.prefix}:{name}")
  for pages in discover()
  for name in pages.templates.env.list_templates()
]


def test_the_walk_finds_the_modules_and_the_guest_review_page() -> None:
  recruiter = {pages.module for pages in discover() if isinstance(pages, RecruiterPages)}
  guest = {pages.module for pages in discover() if isinstance(pages, GuestPages)}

  assert {"intake", "screening", "sharing"} <= recruiter
  assert "sharing" in guest


def test_the_navigation_offers_the_stage_04_and_05_modules_but_not_scorecards() -> None:
  response = client.get(nav()[0].href)

  assert [item.label for item in nav()] == ["Intake", "Screening", "Sharing", "Events"]
  assert ">Sharing</a>" in response.text
  assert ">Scorecards</a>" not in response.text


@pytest.mark.parametrize("item", nav(), ids=lambda item: item.label)
def test_every_nav_link_opens_its_module_home_in_the_recruiter_layout(item: NavItem) -> None:
  response = client.get(item.href)

  assert response.status_code == 200
  assert RAIL in response.text
  assert all(f">{other.label}</a>" in response.text for other in nav())
  assert f'href="{item.href}" aria-current="page"' in response.text


def test_the_root_redirects_to_the_first_module() -> None:
  response = client.get("/", follow_redirects=False)

  assert response.is_redirect
  assert response.headers["location"] == nav()[0].href


def test_a_refused_guest_review_link_shows_no_navigation_or_token() -> None:
  response = client.get(GUEST_REVIEW)

  assert response.status_code == 404
  assert RAIL not in response.text
  assert not any(item.label in response.text for item in nav())
  assert "a-guest-review-link-token" not in response.text
  assert '<meta name="robots" content="noindex">' in response.text


def test_a_refused_guest_review_link_keeps_it_out_of_referrers_and_caches() -> None:
  response = client.get(GUEST_REVIEW)

  assert response.headers["referrer-policy"] == "no-referrer"
  assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("pages", discover(), ids=lambda pages: pages.router.prefix)
def test_every_page_environment_escapes_what_it_renders(pages: Pages) -> None:
  rendered = pages.templates.env.from_string("{{ value }}").render(value="<script>x</script>")

  assert rendered == "&lt;script&gt;x&lt;/script&gt;"


def test_no_template_or_page_module_turns_autoescape_off() -> None:
  hatches = [
    f"{path}:{number}: {line.strip()}"
    for glob, pattern in ESCAPE_HATCHES.items()
    for path in sorted(HERE.rglob(glob))
    for number, line in enumerate(path.read_text().splitlines(), start=1)
    if pattern.search(line)
  ]

  assert not hatches, (
    "Autoescape is all that stands between CV text and a recruiter's session. "
    "Render these values escaped instead:\n" + "\n".join(hatches)
  )


@pytest.mark.parametrize(("pages", "name"), TEMPLATES)
def test_every_template_compiles_and_finds_the_templates_it_names(pages: Pages, name: str) -> None:
  env = pages.templates.env
  assert env.loader is not None
  source, _, _ = env.loader.get_source(env, name)

  env.get_template(name)
  for referenced in meta.find_referenced_templates(env.parse(source)):
    if referenced is not None:
      env.get_template(referenced)


@pytest.mark.parametrize(
  "pages",
  [pages for pages in discover() if isinstance(pages, GuestPages)],
  ids=lambda pages: pages.router.prefix,
)
def test_a_guest_template_cannot_borrow_the_recruiter_layout(pages: GuestPages) -> None:
  template = pages.templates.env.from_string('{% extends "recruiter.html" %}')

  with pytest.raises(jinja2.UndefinedError):
    template.render()


@pytest.mark.parametrize("path", [*(item.href for item in nav()), GUEST_REVIEW])
def test_every_page_allows_only_same_origin_scripts_and_styles(path: str) -> None:
  response = client.get(path)

  assert response.headers["content-security-policy"] == (
    "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
  )


def test_every_page_links_the_vendored_htmx() -> None:
  pages = [client.get(nav()[0].href), client.get(GUEST_REVIEW)]
  script = client.get("/static/htmx.min.js")

  assert all('<script src="/static/htmx.min.js"' in page.text for page in pages)
  assert script.status_code == 200
  assert "javascript" in script.headers["content-type"]


def test_pages_stay_out_of_the_api_contract() -> None:
  assert set(create_app().openapi()["paths"]) == {"/health"}


class OneRecruiter:
  """Accepts every recruiter token as one synthetic actor from `ACTORS`."""

  def __init__(self, alias: str) -> None:
    actor = ACTORS[alias]
    assert isinstance(actor.scope, RecruiterScope)
    self.signed_in = Recruiter(actor.actor_id, actor.scope)

  def recruiter(self, token: str) -> Recruiter | Rejection:
    return self.signed_in

  def reviewer(self, token: str) -> Reviewer | Rejection:
    return Rejection.unknown_key


def signed_in_page(alias: str, path: str = "/intake/") -> str:
  browser = TestClient(create_app(tokens=OneRecruiter(alias)))
  response = browser.get(path, headers={"Authorization": "Bearer synthetic"})
  assert response.status_code == 200
  return response.text


@pytest.mark.parametrize(("alias", "theme"), [("SI_RECRUITER", "silico"), ("CB_T3", "carbon_bank")])
def test_the_signed_in_recruiters_tenant_themes_every_page(alias: str, theme: str) -> None:
  assert f'<html lang="en" data-tenant="{theme}">' in signed_in_page(alias)
  assert f'<html lang="en" data-tenant="{theme}">' in signed_in_page(alias, "/screening/")


def test_a_signed_out_page_keeps_the_default_theme() -> None:
  assert '<html lang="en">' in client.get(nav()[0].href).text
  assert '<html lang="en">' in client.get("/sign-in").text


def test_the_top_bar_shows_the_scope_and_the_demo_accounts_name() -> None:
  silico, carbon_bank = signed_in_page("SI_RECRUITER"), signed_in_page("CB_T3")

  assert all(
    text in silico
    for text in ("Silico", "Client Pod <code>pod_7p2m</code>", "Clearance 2", "Trần Mai Anh")
  )
  assert all(text in carbon_bank for text in ("Carbon Bank", "Clearance 3", "Phạm Thu Trang"))
  assert "Client Pod" not in carbon_bank
  assert all('action="/sign-out"' in page for page in (silico, carbon_bank))


def test_the_account_menu_names_an_actor_outside_the_demo_accounts_by_id() -> None:
  assert "<summary><code>act_6c4md2k7</code></summary>" in signed_in_page("SI_NO_POD")


def test_the_breadcrumb_names_the_module_and_the_page() -> None:
  assert '<a href="/intake/">Intake</a>' in client.get("/intake/").text


def test_every_self_hosted_font_is_served_beside_its_license() -> None:
  stylesheet = client.get("/static/fonts/fonts.css")
  sources = re.findall(r"src: url\(([^)]+)\) format\('woff2'\)", stylesheet.text)
  families = {source.split("/")[0] for source in sources}

  assert families == {"inter", "be-vietnam-pro", "jetbrains-mono"}
  for source in sources:
    font = client.get(f"/static/fonts/{source}")
    assert (font.status_code, font.content[:4]) == (200, b"wOF2"), source
  assert all((STATIC / "fonts" / family / "OFL.txt").is_file() for family in families)


@pytest.mark.parametrize(
  ("moment", "shown"),
  [
    (datetime(2026, 12, 16, 9, 5, tzinfo=UTC), "16 Dec 2026, 16:05 ICT"),
    (datetime(2026, 12, 31, 17, 30, tzinfo=UTC), "01 Jan 2027, 00:30 ICT"),
    (datetime(2026, 12, 16, 23, 0, tzinfo=timezone(timedelta(hours=-5))), "17 Dec 2026, 11:00 ICT"),
  ],
)
def test_pages_show_times_on_the_vietnam_clock_with_utc_in_the_title(
  moment: datetime, shown: str
) -> None:
  utc = moment.astimezone(UTC).isoformat()
  for pages in discover():
    template = pages.templates.env.from_string(
      '{% from "_time.html" import when %}{{ when(moment) }}'
    )
    assert template.render(moment=moment) == f'<time datetime="{utc}" title="{utc}">{shown}</time>'
