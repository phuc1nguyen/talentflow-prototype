"""The showcase demo for #51, end to end through the pages and the worker: the Silico Admin turns AI
scoring off, Silico's CV goes to manual triage while Carbon Bank's is scored, and the Admin turns it
back on and retries the job."""

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from intake.test_stage04_http import CB_SCREEN, SI_SHARE, job_location, upload_cv, upload_fields
from support import SAMPLE_CVS, Postgres, TokenKeys, app_settings, seed_requisitions
from test_ai_scoring_pages import (
  CARBON_BANK_RECRUITER,
  NOTICE,
  ORIGIN,
  SAME_ORIGIN,
  SILICO_ADMIN,
  SILICO_RECRUITER,
  browser,
  flip,
)

from talentflow.__main__ import build_app
from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs
from talentflow.adapters.telemetry.json_lines import JsonLinesSink
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.telemetry import TelemetryEvent

CV = (SAMPLE_CVS / "fixture-s04-si-high-cv.pdf").read_bytes()
BOTH_TENANTS = ["--scope", "ten_silico:pod_7p2m:2", "--scope", "ten_carbon_bank::3", "--once"]


class Recorded(MemorySink):
  """Keeps each event and appends it to `TELEMETRY_PATH`, which the Events pages read."""

  def __init__(self, file: JsonLinesSink) -> None:
    super().__init__()
    self.file = file

  def emit(self, event: TelemetryEvent) -> None:
    super().emit(event)
    self.file.emit(event)


@pytest.fixture
def app(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path
) -> Iterator[tuple[TestClient, Recorded]]:
  seed_requisitions(postgres)
  path = tmp_path / "telemetry.jsonl"
  settings = app_settings(postgres, token_keys, tmp_path).model_copy(
    update={"telemetry_path": path}
  )
  with path.open("a", encoding="utf-8") as stream:
    events = Recorded(JsonLinesSink(stream))
    with TestClient(build_app(settings, events), base_url=ORIGIN) as client:
      yield client, events


def screen(recruiter: TestClient, requisition: str) -> str:
  fields = upload_fields() | {"operation_key": uuid4().hex}
  accepted = upload_cv(recruiter, requisition, fields, content=CV, headers=SAME_ORIGIN)
  return job_location(accepted).removesuffix("/status")


def poll(postgres: Postgres, events: MemorySink) -> None:
  """One worker poll for both Tenants, as `just worker` runs for the demo."""
  database = Database(postgres.app_url)
  try:
    queue, inputs = PostgresJobQueue(database), HandedOffInputs(database)
    mock = DeterministicInference()
    options = worker_options(BOTH_TENANTS)
    assert run_worker(queue, inputs, lambda _tier: mock, options, events) == 0
  finally:
    database.dispose()


def status(recruiter: TestClient, job: str) -> dict[str, object]:
  return recruiter.get(f"{job}/status", headers={"Accept": "application/json"}).json()


def names(events: MemorySink) -> list[str]:
  return [event.event_name for event in events.events]


def test_the_four_demo_steps(app: tuple[TestClient, Recorded], postgres: Postgres) -> None:
  client, events = app
  silico = browser(client, SILICO_ADMIN, SILICO_RECRUITER)
  carbon_bank = browser(client, CARBON_BANK_RECRUITER)

  flip(silico, "off")
  switched = [e for e in events.events if e.event_name == "tenancy.ai_scoring_switched"]
  assert [event.properties["enabled"] for event in switched] == [False]
  assert "tenancy.ai_scoring_switched" in silico.get("/admin/telemetry/").text

  assert NOTICE in silico.get("/intake/").text and NOTICE in silico.get("/screening/").text
  triaged = screen(silico, SI_SHARE)
  poll(postgres, events)
  assert status(silico, triaged) | {"job_id": None} == {
    "job_id": None,
    "status": "triage",
    "attempt": 1,
    "triage_reason": "ai_disabled",
  }
  queue = silico.get("/admin/screening/").text
  assert "<code>ai_disabled</code>" in queue
  assert 'disabled title="Turn AI scoring on first">Retry</button>' in queue

  scored = screen(carbon_bank, CB_SCREEN)
  poll(postgres, events)
  assert status(carbon_bank, scored)["status"] == "completed"
  assert NOTICE not in carbon_bank.get("/intake/").text

  flip(silico, "on")
  job_id = triaged.rsplit("/", 1)[-1]
  queue = silico.get("/admin/screening/").text
  assert f'action="/admin/screening/jobs/{job_id}/retry"' in queue and " disabled " not in queue
  retried = silico.post(f"/admin/screening/jobs/{job_id}/retry", headers=SAME_ORIGIN)
  assert (retried.status_code, retried.url.path) == (200, "/admin/screening/")
  poll(postgres, events)
  assert status(silico, triaged)["status"] == "completed"
  assert "screening.job_retried" in silico.get("/admin/telemetry/").text
  assert names(events).count("screening.job_retried") == 1
  again = silico.post(f"/admin/screening/jobs/{job_id}/retry", headers=SAME_ORIGIN)
  assert again.status_code == 409
  assert names(events).count("screening.job_retried") == 1
