"""Course composition checks with locally generated Ed25519 key pairs."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from support import TokenKeys

from talentflow.__main__ import build_app, main
from talentflow.adapters.http.app import create_app
from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.postgres import Database
from talentflow.config import Settings


def _write_key(path: Path, key: SigningKey) -> Path:
  path.write_bytes(key.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
  return path


@pytest.fixture
def local_settings(tmp_path: Path, token_keys: TokenKeys) -> Settings:
  _write_key(tmp_path / "recruiter.pem", token_keys.recruiter)
  guest_path = _write_key(tmp_path / "guest.pem", token_keys.guest)
  return Settings(
    local_demo_mode=True,
    host="127.0.0.1",
    port=8090,
    database_url=SecretStr("postgres://localhost/demo"),
    recruiter_token_keys=token_keys.recruiter.key_set(),
    guest_token_keys=token_keys.guest.key_set(),
    guest_signing_key_path=guest_path,
  )


def test_mismatched_guest_key_fails_before_bootstrap(
  local_settings: Settings, tmp_path: Path, token_keys: TokenKeys
) -> None:
  _write_key(tmp_path / "guest.pem", token_keys.recruiter)

  with pytest.raises(ValueError, match="guest signing key must match"):
    build_app(local_settings, local_keys=tmp_path)

  assert not (tmp_path / "course-credentials.json").exists()


def test_shared_signing_family_fails_before_bootstrap(
  local_settings: Settings, tmp_path: Path, token_keys: TokenKeys
) -> None:
  settings = local_settings.model_copy(update={"guest_token_keys": token_keys.recruiter.key_set()})

  with pytest.raises(ValueError, match="key families must be distinct"):
    build_app(settings, local_keys=tmp_path)

  assert not (tmp_path / "course-credentials.json").exists()


def test_course_listener_never_uses_forwarded_peer_or_access_logs(
  local_settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  calls: list[dict[str, object]] = []
  monkeypatch.setattr("talentflow.__main__.Settings", lambda: local_settings)
  monkeypatch.setattr("talentflow.__main__.LOCAL_KEYS", tmp_path)

  def in_memory_app(_: Settings) -> FastAPI:
    return create_app()

  monkeypatch.setattr("talentflow.__main__.build_app", in_memory_app)

  def run(app: object, **settings: object) -> None:
    calls.append(settings)

  monkeypatch.setattr("talentflow.__main__.uvicorn.run", run)
  monkeypatch.setattr("sys.argv", ["talentflow"])

  main()

  assert calls == [
    {
      "host": "127.0.0.1",
      "port": 8090,
      "workers": 1,
      "proxy_headers": False,
      "access_log": False,
    }
  ]


@pytest.fixture
def database_pool(monkeypatch: pytest.MonkeyPatch) -> Mock:
  pool = Mock(spec=Database)
  constructor = Mock(return_value=pool)
  monkeypatch.setattr("talentflow.__main__.Database", constructor)
  return constructor


def test_demo_lifespan_disposes_the_pool_on_shutdown(
  local_settings: Settings, tmp_path: Path, database_pool: Mock
) -> None:
  app = build_app(local_settings, local_keys=tmp_path)

  with TestClient(app, base_url="http://127.0.0.1:8090", client=("127.0.0.1", 40001)) as client:
    assert client.get("/health").status_code == 200
    database_pool.return_value.dispose.assert_not_called()

  database_pool.return_value.dispose.assert_called_once_with()


def test_demo_disposes_the_pool_when_app_wiring_fails(
  local_settings: Settings,
  tmp_path: Path,
  database_pool: Mock,
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    "talentflow.__main__.configure_sharing", Mock(side_effect=RuntimeError("cannot wire sharing"))
  )

  with pytest.raises(RuntimeError, match="cannot wire sharing"):
    build_app(local_settings, local_keys=tmp_path)

  database_pool.return_value.dispose.assert_called_once_with()


def test_default_app_needs_no_pool(tmp_path: Path, database_pool: Mock) -> None:
  with TestClient(build_app(Settings(local_demo_mode=False), local_keys=tmp_path)) as client:
    assert client.get("/health").status_code == 200

  database_pool.assert_not_called()
  assert not (tmp_path / "course-credentials.json").exists()
