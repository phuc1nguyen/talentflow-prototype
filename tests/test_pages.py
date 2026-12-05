"""Pages, checked against the modules found by walking `talentflow.adapters.http`."""

import pytest
from fastapi.testclient import TestClient

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.pages import NavItem, RecruiterPages, discover, nav

client = TestClient(create_app())


def test_the_walk_finds_the_recruiter_modules() -> None:
  assert {"intake", "screening", "sharing"} <= {pages.module for pages in discover()}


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


@pytest.mark.parametrize("pages", discover(), ids=lambda pages: pages.module)
def test_every_page_environment_escapes_what_it_renders(pages: RecruiterPages) -> None:
  rendered = pages.templates.env.from_string("{{ value }}").render(value="<script>x</script>")

  assert rendered == "&lt;script&gt;x&lt;/script&gt;"


def test_every_page_links_the_vendored_htmx() -> None:
  page = client.get(nav()[0].href)
  script = client.get("/static/htmx.min.js")

  assert '<script src="/static/htmx.min.js"' in page.text
  assert script.status_code == 200
  assert "javascript" in script.headers["content-type"]


def test_pages_stay_out_of_the_api_contract() -> None:
  assert set(create_app().openapi()["paths"]) == {"/health"}
