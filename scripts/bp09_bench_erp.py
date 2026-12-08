"""Standalone Bench ERP fixture for the coursework replay."""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

FIXTURE_TIME = "2026-12-14T02:00:00Z"
ASSIGNMENT_ID = "assignment_fixture_01"

app = FastAPI(title="Bench ERP simulator")


class RollOff(BaseModel):
  assignment_id: str
  consultant_id: str
  origin_pod_id: str
  skills: list[str]
  rolls_off_at: str


class RollOffFeed(BaseModel):
  fixture_time: str
  roll_offs: list[RollOff]


@app.get("/roll-offs")
def list_roll_offs() -> RollOffFeed:
  return RollOffFeed(
    fixture_time=FIXTURE_TIME,
    roll_offs=[
      RollOff(
        assignment_id=ASSIGNMENT_ID,
        consultant_id="consultant_fixture_01",
        origin_pod_id="pod_fixture_01",
        skills=["Python", "SQL"],
        rolls_off_at="2027-01-04T02:00:00Z",
      ),
    ],
  )


class Placement(BaseModel):
  model_config = ConfigDict(extra="forbid")

  assignment_id: str
  placement_id: str


class PlacementReceipt(BaseModel):
  assignment_id: str
  placement_id: str
  receipt_id: str
  received_at: str


@app.post("/placements")
def receive_placement(placement: Placement) -> PlacementReceipt:
  if placement.assignment_id != ASSIGNMENT_ID or placement.placement_id != "placement_fixture_01":
    raise HTTPException(status_code=404, detail="Unknown placement fixture")

  return PlacementReceipt(
    assignment_id=placement.assignment_id,
    placement_id=placement.placement_id,
    receipt_id="receipt_fixture_01",
    received_at=FIXTURE_TIME,
  )
