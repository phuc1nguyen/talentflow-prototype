"""The AI scoring switch in the browser: the Admin flips it for one Tenant, and that Tenant's
Recruiters see a notice on Intake and Screening while it is off."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import Postgres, TokenKeys, app_settings, seed_requisitions

from talentflow.__main__ import build_app
from talentflow.adapters.telemetry.memory import MemorySink

ORIGIN = "http://127.0.0.1:8090"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
SILICO_ADMIN, CARBON_BANK_ADMIN = "act_8s3vn6q1", "act_2w7kd4m9"
SILICO_RECRUITER, CARBON_BANK_RECRUITER = "act_2c7hn5q8", "act_4d7yr5v2"
NOTICE = "AI scoring is off for"


@pytest.fixture
def app(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path
) -> Iterator[tuple[TestClient, MemorySink]]:
  seed_requisitions(postgres)
  events = MemorySink()
  with TestClient(
    build_app(app_settings(postgres, token_keys, tmp_path), events), base_url=ORIGIN
  ) as client:
    yield client, events


def browser(client: TestClient, *actors: str) -> TestClient:
  """A fresh browser on the same app, signed in as each actor in turn, so it holds one cookie per
  kind."""
  fresh = TestClient(client.app, base_url=ORIGIN)
  for actor in actors:
    assert fresh.post("/sign-in", headers=SAME_ORIGIN, data={"actor": actor}).status_code == 200
  return fresh


def flip(admin: TestClient, value: str) -> str:
  response = admin.post(
    "/admin/tenancy/ai-scoring", headers=SAME_ORIGIN, data={"ai_scoring": value}
  )
  assert (response.status_code, response.url.path) == (200, "/admin/tenancy/")
  return response.text


def notices(recruiter: TestClient) -> list[bool]:
  return [NOTICE in recruiter.get(path).text for path in ("/intake/", "/screening/")]


def test_the_admin_turns_ai_scoring_off_for_its_tenant_alone(
  app: tuple[TestClient, MemorySink],
) -> None:
  client, events = app
  demo = browser(client, SILICO_ADMIN, SILICO_RECRUITER)
  carbon_bank = browser(client, CARBON_BANK_RECRUITER)
  assert notices(demo) == notices(carbon_bank) == [False, False]
  assert "Turn AI scoring off" in demo.get("/admin/tenancy/").text

  page = flip(demo, "off")

  assert "Turn AI scoring on" in page and "<code>ai_disabled</code>" in page
  assert notices(demo) == [True, True]
  assert notices(carbon_bank) == [False, False]
  assert "Turn AI scoring off" in browser(client, CARBON_BANK_ADMIN).get("/admin/tenancy/").text
  switched = [event for event in events.events if event.event_name == "tenancy.ai_scoring_switched"]
  assert [
    (event.tenant_context.tenant.value, event.properties["enabled"]) for event in switched
  ] == [("ten_silico", False)]

  assert "Turn AI scoring off" in flip(demo, "on")
  assert notices(demo) == [False, False]


@pytest.mark.parametrize("data", [{}, {"ai_scoring": "maybe"}, {"ai_scoring": "true"}])
def test_the_switch_refuses_any_value_but_on_or_off(
  app: tuple[TestClient, MemorySink], data: dict[str, str]
) -> None:
  client, events = app
  admin = browser(client, SILICO_ADMIN)

  response = admin.post("/admin/tenancy/ai-scoring", headers=SAME_ORIGIN, data=data)

  assert response.status_code == 422
  assert not events.events


def test_a_recruiter_cannot_reach_the_switch(app: tuple[TestClient, MemorySink]) -> None:
  client, events = app
  recruiter = browser(client, SILICO_RECRUITER)

  response = recruiter.post(
    "/admin/tenancy/ai-scoring", headers=SAME_ORIGIN, data={"ai_scoring": "off"}
  )

  assert response.status_code == 401
  assert notices(recruiter) == [False, False]
  assert not events.events
