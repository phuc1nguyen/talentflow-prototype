"""Standalone VN-PaySync payroll lock-calendar simulator for synthetic BP09 data."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

_FIXTURE_TIME = datetime(2026, 12, 14, 2, tzinfo=UTC)
_LOCK_START = datetime(2026, 12, 13, 2, tzinfo=UTC)
_LOCK_END = datetime(2026, 12, 15, 2, tzinfo=UTC)
_TIMESTAMP_PATTERN = (
  r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
  r"(\.[0-9]{1,6})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$"
)

app = FastAPI(title="VN-PaySync simulator")


class LockCalendarResponse(BaseModel):
  fixture_time: datetime
  at: datetime
  lock_start: datetime
  lock_end: datetime
  is_payroll_locked: bool


@app.get("/lock-calendar")
async def lock_calendar(
  at: Annotated[
    str | None, Query(pattern=_TIMESTAMP_PATTERN, description="Timestamp with a UTC offset")
  ] = None,
) -> LockCalendarResponse:
  """Check the fixture lock period, including its start and excluding its end."""
  instant = _FIXTURE_TIME
  if at is not None:
    try:
      instant = datetime.fromisoformat(at).astimezone(UTC)
    except (ValueError, OverflowError) as exc:
      raise HTTPException(status_code=422, detail="Invalid calendar timestamp") from exc

  return LockCalendarResponse(
    fixture_time=_FIXTURE_TIME,
    at=instant,
    lock_start=_LOCK_START,
    lock_end=_LOCK_END,
    is_payroll_locked=_LOCK_START <= instant < _LOCK_END,
  )
