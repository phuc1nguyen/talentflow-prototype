"""Manage isolated synthetic Postgres 16 profiles for the localhost demo."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
KEYS = ROOT / ".keys"
DOCKER_IMAGE = "postgres:16"
DATABASE = "talentflow_course"
OWNER = "talentflow_owner"
APP = "talentflow_demo"
LABEL = "org.talentflow.synthetic-profile"


@dataclass(frozen=True)
class Profile:
  name: str

  def __post_init__(self) -> None:
    if re.fullmatch(r"[a-z][a-z0-9-]{0,23}", self.name) is None:
      raise ValueError("Use a profile name with up to 24 lower-case letters, digits or hyphens")

  @property
  def container(self) -> str:
    checkout = hashlib.sha256(os.fsencode(ROOT)).hexdigest()[:12]
    return f"talentflow-{checkout}-{self.name}"

  @property
  def volume(self) -> str:
    return f"{self.container}-data"

  @property
  def secret_file(self) -> Path:
    return KEYS / f"db-{self.name}.json"


def _private_write(path: Path, content: str) -> None:
  KEYS.mkdir(mode=0o700, exist_ok=True)
  with tempfile.NamedTemporaryFile(mode="w", dir=KEYS, delete=False) as file:
    temporary = Path(file.name)
    try:
      file.write(content)
      file.close()
      temporary.replace(path)
    finally:
      temporary.unlink(missing_ok=True)


@contextmanager
def _profile_lock(profile: Profile) -> Generator[None]:
  import fcntl

  KEYS.mkdir(mode=0o700, exist_ok=True)
  path = KEYS / f"db-{profile.name}.lock"
  with os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR, 0o600), "r+") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    yield


def _passwords(profile: Profile, *, first_use: bool = False) -> dict[str, str]:
  if first_use and not profile.secret_file.exists():
    _private_write(
      profile.secret_file,
      json.dumps({role: secrets.token_hex(24) for role in ("postgres", OWNER, APP)}),
    )
  return cast(dict[str, str], json.loads(profile.secret_file.read_text()))


def _docker(*args: str, env: dict[str, str] | None = None) -> str:
  result = subprocess.run(["docker", *args], env=env, capture_output=True, text=True, check=False)
  if result.returncode:
    raise ValueError(f"Docker {args[0]} failed for the selected synthetic profile")
  return result.stdout.strip()


def _exists(kind: str, name: str) -> bool:
  if kind == "container":
    names = _docker(kind, "ls", "--all", "--format", "{{.Names}}")
  else:
    names = _docker(kind, "ls", "--format", "{{.Name}}")
  return name in names.splitlines()


def _check_label(kind: str, name: str, profile: Profile) -> None:
  labels = ".Config.Labels" if kind == "container" else ".Labels"
  found = _docker(kind, "inspect", "--format", f'{{{{index {labels} "{LABEL}"}}}}', name)
  if found != profile.container:
    raise ValueError(f"The {kind} name belongs to another Docker resource")


def _port(profile: Profile) -> str:
  host, separator, port = _docker("port", profile.container, "5432/tcp").partition(":")
  if not separator or host != "127.0.0.1" or not port.isascii() or not port.isdecimal():
    raise ValueError("The synthetic Postgres port must be bound to 127.0.0.1 only")
  return port


def _url(role: str, password: str, port: str, database: str = DATABASE) -> str:
  return f"postgresql://{role}:{password}@127.0.0.1:{port}/{database}"


def db_up(profile: Profile) -> None:
  if not _exists("volume", profile.volume):
    _docker("volume", "create", "--label", f"{LABEL}={profile.container}", profile.volume)
  _check_label("volume", profile.volume, profile)
  passwords = _passwords(profile, first_use=True)
  if _exists("container", profile.container):
    _check_label("container", profile.container, profile)
    _docker("container", "start", profile.container)
  else:
    _docker(
      "run",
      "--detach",
      "--name",
      profile.container,
      "--label",
      f"{LABEL}={profile.container}",
      "--publish",
      "127.0.0.1::5432",
      "--env",
      "POSTGRES_PASSWORD",
      "--mount",
      f"source={profile.volume},target=/var/lib/postgresql/data",
      DOCKER_IMAGE,
      env={**os.environ, "POSTGRES_PASSWORD": passwords["postgres"]},
    )

  port = _port(profile)
  admin_url = _url("postgres", passwords["postgres"], port, "postgres")
  for _ in range(60):
    try:
      with psycopg.connect(admin_url, autocommit=True, connect_timeout=1) as connection:
        if connection.info.server_version // 10000 != 16:
          raise ValueError("The demo requires Postgres 16")
        roles = connection.execute("SELECT rolname FROM pg_roles WHERE rolname = %s", (OWNER,))
        if roles.fetchone() is None:
          connection.execute(
            sql.SQL("CREATE ROLE {} LOGIN CREATEROLE NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
              sql.Identifier(OWNER), sql.Literal(passwords[OWNER])
            )
          )
        databases = connection.execute(
          "SELECT datname FROM pg_database WHERE datname = %s", (DATABASE,)
        )
        if databases.fetchone() is None:
          connection.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
              sql.Identifier(DATABASE), sql.Identifier(OWNER)
            )
          )
      break
    except psycopg.OperationalError:
      time.sleep(1)
  else:
    raise ValueError("Synthetic Postgres did not become ready")

  settings = {
    "TALENTFLOW_DEMO_PROFILE": profile.name,
    "MIGRATION_DATABASE_URL": _url(OWNER, passwords[OWNER], port),
    "DATABASE_URL": _url(APP, passwords[APP], port),
    "GUEST_SIGNING_KEY_PATH": str(KEYS / "guest.pem"),
    "HOST": "127.0.0.1",
  }
  exports = "".join(f"export {key}={shlex.quote(value)}\n" for key, value in settings.items())
  _private_write(KEYS / f"demo-{profile.name}.env", exports)
  _private_write(KEYS / "demo.env", exports)
  print(f"Postgres 16 profile {profile.name} is ready. Run source .keys/demo.env")


def db_reset(profile: Profile) -> None:
  found_container = _exists("container", profile.container)
  found_volume = _exists("volume", profile.volume)
  if found_container:
    _check_label("container", profile.container, profile)
  if found_volume:
    _check_label("volume", profile.volume, profile)
  if found_container:
    _docker("container", "rm", "--force", profile.container)
  if found_volume:
    _docker("volume", "rm", profile.volume)
  print(f"Removed synthetic database resources for profile {profile.name}")


def _selected() -> tuple[str, str, str]:
  profile = Profile(os.environ["TALENTFLOW_DEMO_PROFILE"])
  _check_label("container", profile.container, profile)
  passwords, port = _passwords(profile), _port(profile)
  owner_url, app_url = _url(OWNER, passwords[OWNER], port), _url(APP, passwords[APP], port)
  if os.getenv("MIGRATION_DATABASE_URL") != owner_url or os.getenv("DATABASE_URL") != app_url:
    raise ValueError("Source the selected synthetic profile's environment first")
  return owner_url, app_url, passwords[APP]


def migrate() -> None:
  selected = _selected() if "TALENTFLOW_DEMO_PROFILE" in os.environ else None
  command.upgrade(Config(ROOT / "alembic.ini"), "head")
  if selected is None:
    return
  owner_url, app_url, password = selected
  with psycopg.connect(owner_url) as connection:
    if connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP,)).fetchone() is None:
      connection.execute(
        sql.SQL("""
          CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOBYPASSRLS PASSWORD {}
          IN ROLE talentflow_app
        """).format(sql.Identifier(APP), sql.Literal(password))
      )
  from talentflow.adapters.postgres import Database

  Database(app_url).dispose()


_SCREENING_REQUISITIONS = (
  ("ten_silico", "req_2c7hn5q8", "pod_7p2m", "Silico case systems specialist"),
  ("ten_silico", "req_9k2mz7r6", "pod_8v6n", "Silico operations analyst"),
  ("ten_silico", "req_3p7mx6d9", "pod_7p2m", "Silico data quality specialist"),
  ("ten_carbon_bank", "req_4d7yr5v2", None, "Carbon Bank reconciliation analyst"),
)
_SCREENING_POLICY_VERSION = "bp02-criteria-v1"
_SCREENING_CRITERIA = (
  {"key": "sql", "points": 25, "span": "SQL joins for case reconciliation"},
  {"key": "queue", "points": 35, "span": "Hàng đợi bất đồng bộ / async job queue"},
  {"key": "audit", "points": 25, "span": "Đối soát nhật ký / audit trail reconciliation"},
  {"key": "continuity", "points": 15, "span": "Disaster-recovery rehearsal"},
)


def install_demo_fixtures(owner_url: str) -> None:
  """Seed synthetic prerequisite rows under a migrated schema owner."""
  with psycopg.connect(owner_url) as connection:
    # The schema owner installs the synthetic parent rows. The table lock keeps this
    # transaction's temporary owner exemption invisible to concurrent connections.
    connection.execute("ALTER TABLE client_pods NO FORCE ROW LEVEL SECURITY")
    connection.execute("""
      INSERT INTO client_pods (id, tenant_id, name) VALUES
        ('pod_7p2m', 'ten_silico', 'Reference Pod'), ('pod_8v6n', 'ten_silico', 'Other Pod')
      ON CONFLICT (id) DO NOTHING
    """)
    parent_count = connection.execute("""
      SELECT count(*) FROM client_pods
      WHERE tenant_id = 'ten_silico' AND id IN ('pod_7p2m', 'pod_8v6n')
    """).fetchone()
    if parent_count != (2,):
      raise ValueError("The synthetic Client Pod IDs conflict with the existing data")
    connection.execute("ALTER TABLE client_pods FORCE ROW LEVEL SECURITY")
    connection.execute("ALTER TABLE intake_requisitions NO FORCE ROW LEVEL SECURITY")
    for tenant, ref, pod, title in _SCREENING_REQUISITIONS:
      connection.execute(
        """
        INSERT INTO intake_requisitions (tenant_id, id, pod_id, title, policy_version, criteria)
        VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (tenant_id, id) DO NOTHING
        """,
        (tenant, ref, pod, title, _SCREENING_POLICY_VERSION, Jsonb(_SCREENING_CRITERIA)),
      )
      persisted = connection.execute(
        """
        SELECT pod_id, title, policy_version, criteria
        FROM intake_requisitions WHERE tenant_id = %s AND id = %s
        """,
        (tenant, ref),
      ).fetchone()
      if persisted != (pod, title, _SCREENING_POLICY_VERSION, list(_SCREENING_CRITERIA)):
        raise ValueError("A synthetic Screening Requisition conflicts with the existing data")
    connection.execute("ALTER TABLE intake_requisitions FORCE ROW LEVEL SECURITY")


def seed_demo() -> str:
  owner_url, app_url, _ = _selected()
  install_demo_fixtures(owner_url)
  return app_url


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  commands = parser.add_subparsers(dest="command", required=True)
  commands.add_parser("up").add_argument("profile", default="demo", nargs="?")
  commands.add_parser("reset").add_argument("profile")
  commands.add_parser("migrate")
  commands.add_parser("seed-demo")
  commands.add_parser("seed-stage07")
  stage05 = commands.add_parser("seed-stage05")
  variants = stage05.add_mutually_exclusive_group()
  variants.add_argument("--replacement", action="store_true")
  variants.add_argument("--carbon-control", action="store_true")
  args = parser.parse_args()
  try:
    match args.command:
      case "up" | "reset":
        profile = Profile(args.profile)
        with _profile_lock(profile):
          action = db_up if args.command == "up" else db_reset
          action(profile)
      case "migrate":
        migrate()
      case "seed-demo":
        from seed_stage07 import install_stage07

        owner_url, _, _ = _selected()
        install_demo_fixtures(owner_url)
        install_stage07(owner_url)
      case "seed-stage07":
        from seed_stage07 import install_stage07

        owner_url, _, _ = _selected()
        install_stage07(owner_url)
      case "seed-stage05":
        from talentflow.adapters.postgres import Database
        from talentflow.adapters.postgres.shortlists.seed import (
          approve_fixture_replacement,
          seed_carbon_control,
          seed_stage05,
        )

        database = Database(seed_demo())
        try:
          if args.replacement:
            approve_fixture_replacement(database)
          elif args.carbon_control:
            seed_carbon_control(database)
          else:
            seed_stage05(database)
        finally:
          database.dispose()
      case _:
        parser.error("Unknown synthetic database command")
  except (KeyError, OSError, psycopg.Error, SQLAlchemyError, ValueError) as error:
    if isinstance(error, ValueError):
      sys.exit(str(error))
    sys.exit("Synthetic database setup failed. Check Docker and the selected database profile.")


if __name__ == "__main__":
  main()
