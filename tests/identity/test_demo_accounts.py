"""Picking a demo account on the running app, against Postgres, signs in with its scope."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import Postgres, TokenKeys, app_settings, seed_requisitions

from talentflow.__main__ import build_app
from talentflow.adapters.http.auth import ADMIN_COOKIE, RECRUITER_COOKIE
from talentflow.adapters.http.pages import admin_nav
from talentflow.adapters.identity.demo_accounts import (
  ADMINS,
  RECRUITERS,
  AdminAccount,
  RecruiterAccount,
)
from talentflow.adapters.telemetry.memory import MemorySink

ORIGIN = "http://127.0.0.1:8090"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}


@pytest.mark.parametrize("account", RECRUITERS, ids=lambda account: account.recruiter.actor.value)
def test_picking_a_recruiter_account_lands_in_the_app_with_its_scope(
  account: RecruiterAccount, postgres: Postgres, token_keys: TokenKeys, tmp_path: Path
) -> None:
  seed_requisitions(postgres)
  app = build_app(app_settings(postgres, token_keys, tmp_path), MemorySink())
  verifier = token_keys.verifier()

  with TestClient(app, base_url=ORIGIN) as browser:
    picked = browser.post(
      "/sign-in", headers=SAME_ORIGIN, data={"actor": account.recruiter.actor.value}
    )
    token = browser.cookies[RECRUITER_COOKIE]

  assert verifier.recruiter(token) == account.recruiter
  assert (picked.status_code, picked.url.path) == (200, "/intake/")
  assert account.name in picked.text
  assert f"Clearance {account.recruiter.scope.clearance.value}" in picked.text


@pytest.mark.parametrize("account", ADMINS, ids=lambda account: account.admin.actor.value)
def test_picking_an_admin_account_lands_in_the_admin_pages_of_its_tenant(
  account: AdminAccount, postgres: Postgres, token_keys: TokenKeys, tmp_path: Path
) -> None:
  app = build_app(app_settings(postgres, token_keys, tmp_path), MemorySink())

  with TestClient(app, base_url=ORIGIN) as browser:
    picked = browser.post(
      "/sign-in", headers=SAME_ORIGIN, data={"actor": account.admin.actor.value}
    )
    token = browser.cookies[ADMIN_COOKIE]

  assert token_keys.verifier().admin(token) == account.admin
  assert (picked.status_code, picked.url.path) == (200, admin_nav()[0].href)
  assert account.name in picked.text
  assert RECRUITER_COOKIE not in picked.headers.get("set-cookie", "")
