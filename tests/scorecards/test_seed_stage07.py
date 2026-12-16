"""The Stage 07 demo seed keeps a completed panel and refuses a stored panel that drifted."""

import pytest
from scorecards.test_postgres import (
  ANSWERS_A,
  ANSWERS_B,
  DEBRIEF,
  DEBRIEF_DECISION,
  DEBRIEF_REASON,
  REVIEWER_A,
  REVIEWER_B,
)
from seed_stage07 import install_stage07
from support import CARBON_BANK, Postgres, recruiter

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.scorecards import PostgresScorecards
from talentflow.core.scorecards import DEFAULT_PANEL
from talentflow.core.tenancy import ConfidentialityTier


def test_repeat_seed_preserves_completed_panel_and_refuses_fixture_drift(
  database: Database, postgres: Postgres, monkeypatch: pytest.MonkeyPatch
) -> None:
  install_stage07(postgres.owner_url)
  review = PostgresScorecards(database)
  scope = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.restricted)
  a = review.submit(REVIEWER_A, DEFAULT_PANEL, 1, ANSWERS_A)
  b = review.submit(REVIEWER_B, DEFAULT_PANEL, 1, ANSWERS_B)
  debrief = review.save_debrief(scope, DEFAULT_PANEL, DEBRIEF, DEBRIEF_DECISION, DEBRIEF_REASON)
  complete = review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF)
  assert set(complete.submissions) == {a, b}
  assert complete.revealed_at is not None
  assert complete.debrief == debrief

  install_stage07(postgres.owner_url)
  assert review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF) == complete

  monkeypatch.setattr("seed_stage07.DOSSIER", "Changed synthetic dossier.")
  with pytest.raises(ValueError, match="The stored synthetic panel conflicts with the fixture"):
    install_stage07(postgres.owner_url)
  assert review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF) == complete
