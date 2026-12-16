"""Picking a demo account on the running app, against Postgres, signs in with its scope."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import Postgres, TokenKeys, app_settings, seed_requisitions

from talentflow.__main__ import build_app
from talentflow.adapters.http.auth import RECRUITER_COOKIE
from talentflow.adapters.identity.demo_accounts import RECRUITERS, RecruiterAccount
from talentflow.adapters.identity.tokens import JwtTokenVerifier
from talentflow.adapters.telemetry.memory import MemorySink

ORIGIN = "http://127.0.0.1:8090"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}


@pytest.mark.parametrize("account", RECRUITERS, ids=lambda account: account.recruiter.actor.value)
def test_picking_a_recruiter_account_lands_in_the_app_with_its_scope(
  account: RecruiterAccount, postgres: Postgres, token_keys: TokenKeys, tmp_path: Path
) -> None:
  seed_requisitions(postgres)
  app = build_app(app_settings(postgres, token_keys, tmp_path), MemorySink())
  verifier = JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )

  with TestClient(app, base_url=ORIGIN) as browser:
    picked = browser.post(
      "/sign-in", headers=SAME_ORIGIN, data={"actor": account.recruiter.actor.value}
    )
    token = browser.cookies[RECRUITER_COOKIE]

  assert verifier.recruiter(token) == account.recruiter
  assert (picked.status_code, picked.url.path) == (200, "/intake/")
  assert account.name in picked.text
  assert f"Clearance {account.recruiter.scope.clearance.value}" in picked.text
