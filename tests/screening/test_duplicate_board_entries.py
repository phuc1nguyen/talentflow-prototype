"""Check the synthetic sourcing rows used by the Artifact 10 walkthrough."""

import json
from pathlib import Path
from typing import TypedDict, cast


class BoardEntry(TypedDict):
  board: str
  source_ref: str
  candidate_key: str
  requisition_id: str
  cv_path: str


def test_duplicate_board_rows_share_one_candidate_and_cv() -> None:
  fixture = Path(__file__).with_name("fixtures") / "duplicate-board-entries.json"
  entries = cast(list[BoardEntry], json.loads(fixture.read_text(encoding="utf-8")))

  assert len(entries) == 2
  assert {entry["board"] for entry in entries} == {"ITviec", "TopDev"}
  source_refs = {entry["source_ref"].strip() for entry in entries}
  assert len(source_refs) == 2
  assert "" not in source_refs
  candidate_keys = {entry["candidate_key"] for entry in entries}
  assert len(candidate_keys) == 1
  assert all(key.strip() for key in candidate_keys)
  assert {entry["requisition_id"] for entry in entries} == {"req_4d7yr5v2"}
  high_fit_cv = "src/talentflow/adapters/http/intake/sample_cvs/fixture-s04-si-high-cv.pdf"
  assert {entry["cv_path"] for entry in entries} == {high_fit_cv}
  assert (fixture.parents[3] / high_fit_cv).read_bytes().startswith(b"%PDF-")
