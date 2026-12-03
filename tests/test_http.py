from fastapi.testclient import TestClient

from talentflow import VERSION
from talentflow.adapters.http.app import create_app


def test_health_reports_the_version() -> None:
  response = TestClient(create_app()).get("/health")

  assert response.status_code == 200
  assert response.json() == {"status": "ok", "version": VERSION}
