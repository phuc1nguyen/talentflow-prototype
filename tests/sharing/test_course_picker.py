"""The local picker reads the real seeded projection with the non-owner application login."""

import json
import re
from pathlib import Path
from typing import cast

from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from support import Postgres, TokenKeys

from talentflow.__main__ import build_app
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists.seed import seed_stage05
from talentflow.config import Settings

ORIGIN = "http://127.0.0.1:8090"


def test_real_course_picker_uses_each_verified_actor_scope(
  postgres: Postgres, database: Database, token_keys: TokenKeys, tmp_path: Path
) -> None:
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
        INSERT INTO client_pods (id, tenant_id, name)
        VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod'),
               ('pod_8v6n', 'ten_silico', 'Comparison Pod')
        ON CONFLICT DO NOTHING
      """)
    )
  seed_stage05(database)
  for name, key in (("recruiter", token_keys.recruiter), ("guest", token_keys.guest)):
    (tmp_path / f"{name}.pem").write_bytes(
      key.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
  app = build_app(
    Settings(
      local_demo_mode=True,
      host="127.0.0.1",
      port=8090,
      recruiter_token_keys=token_keys.recruiter.key_set(),
      guest_token_keys=token_keys.guest.key_set(),
      guest_signing_key_path=tmp_path / "guest.pem",
      database_url=SecretStr(postgres.app_url),
    ),
    local_keys=tmp_path,
  )
  credentials = cast(
    "dict[str, str]", json.loads((tmp_path / "course-credentials.json").read_text())
  )

  def picker(alias: str | None = None) -> str:
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 40001)) as browser:
      if alias is not None:
        form = browser.get("/sign-in")
        nonce = re.search(r'name="csrf" value="([^"]+)"', form.text)
        assert nonce is not None
        response = browser.post(
          "/sign-in",
          headers={"Origin": ORIGIN},
          data={"csrf": nonce[1], "credential": credentials[alias]},
          follow_redirects=False,
        )
        assert response.status_code == 303
      result = browser.get("/sharing/")
      assert result.status_code == 200
      return result.text

  assert "data-source-shortlist" not in picker()
  silico = picker("SI_RECRUITER")
  assert set(re.findall(r'data-source-shortlist="([^"]+)"', silico)) == {
    "ssl_7f2pk4x8",
    "ssl_6b3zr7j2",
    "ssl_9q4pn2s5",
  }
  assert "Đối soát nhật ký / audit trail reconciliation" in silico
  assert "Candidate A" in silico
  assert "cv-marker@bp02.invalid" not in silico
  assert "Kiteglass Sample Works" not in silico
  assert "Carbon panel access control" not in silico
  assert "No approved Shortlists are available" in picker("SI_NO_POD")
  assert re.findall(r'data-source-shortlist="([^"]+)"', picker("SI_RECRUITER_OTHER_POD")) == [
    "ssl_3v6nb2w9"
  ]
  assert "data-source-shortlist" not in picker("CB_REVIEWER_A")
  carbon = picker("CB_T2")
  assert re.findall(r'data-source-shortlist="([^"]+)"', carbon) == ["ssl_5d8mr3h7"]
  assert "Carbon panel access control" in carbon
