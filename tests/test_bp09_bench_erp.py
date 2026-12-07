from bp09_bench_erp import app
from fastapi.testclient import TestClient


def test_roll_off_feed_returns_the_fixed_synthetic_assignment() -> None:
  with TestClient(app) as client:
    response = client.get("/roll-offs")
    assert client.get("/roll-offs").json() == response.json()

  assert response.status_code == 200
  assert response.json() == {
    "fixture_time": "2026-12-14T02:00:00Z",
    "roll_offs": [
      {
        "assignment_id": "assignment_fixture_01",
        "consultant_id": "consultant_fixture_01",
        "origin_pod_id": "pod_fixture_01",
        "skills": ["Python", "SQL"],
        "rolls_off_at": "2027-01-04T02:00:00Z",
      }
    ],
  }


def test_known_placement_returns_the_same_fixture_receipt_on_retry() -> None:
  payload = {
    "assignment_id": "assignment_fixture_01",
    "placement_id": "placement_fixture_01",
  }
  with TestClient(app) as client:
    response = client.post("/placements", json=payload)
    assert client.post("/placements", json=payload).json() == response.json()

  assert response.status_code == 200
  assert response.json() == {
    **payload,
    "receipt_id": "receipt_fixture_01",
    "received_at": "2026-12-14T02:00:00Z",
  }


def test_placement_for_an_unknown_assignment_does_not_return_a_receipt() -> None:
  with TestClient(app) as client:
    response = client.post(
      "/placements",
      json={"assignment_id": "assignment_unknown", "placement_id": "placement_fixture_01"},
    )

  assert response.status_code == 404
  assert response.json() == {"detail": "Unknown placement fixture"}
