"""Pages, checked against the modules found by walking `talentflow.adapters.http`."""

import re

import jinja2
import pytest
from fastapi.testclient import TestClient
from jinja2 import meta

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.pages import (
  HERE,
  GuestPages,
  NavItem,
  Pages,
  RecruiterPages,
  discover,
  nav,
)

client = TestClient(create_app())
GUEST_REVIEW = "/guest/sharing/a-guest-review-link-token"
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


def test_the_navigation_offers_only_the_stage_04_modules() -> None:
  response = client.get(nav()[0].href)

  assert [item.label for item in nav()] == ["Intake", "Screening"]
  assert ">Sharing</a>" not in response.text
  assert ">Scorecards</a>" not in response.text


@pytest.mark.parametrize("item", nav(), ids=lambda item: item.label)
def test_every_nav_link_opens_its_module_home_in_the_recruiter_layout(item: NavItem) -> None:
  response = client.get(item.href)

  assert response.status_code == 200
  assert "<nav>" in response.text
  assert all(f">{other.label}</a>" in response.text for other in nav())
  assert f'href="{item.href}" aria-current="page"' in response.text


def test_the_root_redirects_to_the_first_module() -> None:
  response = client.get("/", follow_redirects=False)

  assert response.is_redirect
  assert response.headers["location"] == nav()[0].href


def test_the_guest_review_page_renders_without_navigation_or_other_modules() -> None:
  response = client.get(GUEST_REVIEW)

  assert response.status_code == 200
  assert "<nav>" not in response.text
  assert not any(item.label in response.text for item in nav())
  assert "a-guest-review-link-token" not in response.text
  assert '<meta name="robots" content="noindex">' in response.text


def test_the_guest_review_page_keeps_its_link_out_of_referrers_and_caches() -> None:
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
