import pytest
from bp09_vn_paysync import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_lock_calendar_defaults_to_the_same_synthetic_fixture_time() -> None:
  expected = {
    "fixture_time": "2026-12-14T02:00:00Z",
    "at": "2026-12-14T02:00:00Z",
    "lock_start": "2026-12-13T02:00:00Z",
    "lock_end": "2026-12-15T02:00:00Z",
    "is_payroll_locked": True,
  }

  for _ in range(2):
    response = client.get("/lock-calendar")
    assert response.status_code == 200
    assert response.json() == expected


@pytest.mark.parametrize(
  ("at", "is_locked"),
  [
    ("2026-12-13T01:59:59Z", False),
    ("2026-12-13T02:00:00Z", True),
    ("2026-12-14T02:00:00Z", True),
    ("2026-12-15T01:59:59Z", True),
    ("2026-12-15T02:00:00Z", False),
    ("2026-12-15T02:00:01Z", False),
  ],
)
def test_lock_calendar_uses_a_half_open_window(at: str, is_locked: bool) -> None:
  response = client.get("/lock-calendar", params={"at": at})

  assert response.status_code == 200
  assert response.json()["at"] == at
  assert response.json()["is_payroll_locked"] is is_locked


def test_lock_calendar_treats_vietnam_offset_as_the_same_instant() -> None:
  utc = client.get("/lock-calendar", params={"at": "2026-12-14T02:00:00Z"})
  vietnam = client.get("/lock-calendar", params={"at": "2026-12-14T09:00:00+07:00"})

  assert utc.status_code == vietnam.status_code == 200
  assert utc.json() == vietnam.json()


@pytest.mark.parametrize(
  "at",
  [
    "invalid",
    "2026-12-14T09:00:00",
    "2026-02-30T09:00:00Z",
    "2026-12-14T09:00:00+07:60",
    "0001-01-01T00:00:00+01:00",
  ],
)
def test_lock_calendar_rejects_invalid_or_timezone_free_timestamps(at: str) -> None:
  assert client.get("/lock-calendar", params={"at": at}).status_code == 422
