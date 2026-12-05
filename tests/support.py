"""Shared test helpers: the Postgres cluster and databases the fixtures yield, and migrating them.

`pyproject.toml` puts `tests` on the path, as it does `scripts`, so a test imports these as
`from support import Postgres`.
"""

from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
import sqlalchemy
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection
from sqlalchemy.pool import NullPool

from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.postgres import sqlalchemy_url
from talentflow.core.tenancy import ClientPodId, ConfidentialityTier, RecruiterScope, TenantId

ROOT = Path(__file__).parents[1]
TEMPLATE = "talentflow_template"
# LOGIN and CREATEROLE but not a superuser: it runs every migration and owns every test database,
# so FORCE and ownership are exercised as they are outside tests.
OWNER = "talentflow_owner"
# A member of talentflow_app: what the app logs in as, so every policy applies to it.
APP_LOGIN = "talentflow_tester"
PASSWORD = "synthetic"


@contextmanager
def autocommit(database_url: str) -> Generator[Connection]:
  engine = sqlalchemy.create_engine(
    sqlalchemy_url(database_url), isolation_level="AUTOCOMMIT", poolclass=NullPool
  )
  try:
    with engine.connect() as connection:
      yield connection
  finally:
    engine.dispose()


@dataclass(frozen=True)
class Cluster:
  """One Postgres 16 container. `superuser_url` is the container's own login."""

  superuser_url: str

  def url(self, database: str, *, login: str | None = None) -> str:
    """`superuser_url` pointed at `database`, as `login` (with the test password) if given."""
    parts = urlsplit(self.superuser_url)
    netloc = parts.netloc if login is None else f"{login}:{PASSWORD}@{parts.hostname}:{parts.port}"
    return urlunsplit(parts._replace(netloc=netloc, path=f"/{database}"))

  def create_database(self, name: str, *, template: str | None = None) -> None:
    copy = f" TEMPLATE {template}" if template else ""
    with autocommit(self.superuser_url) as superuser:
      superuser.execute(sqlalchemy.text(f"CREATE DATABASE {name} OWNER {OWNER}{copy}"))


@dataclass(frozen=True)
class Postgres:
  """One test's database, a copy of the migrated template."""

  superuser_url: str
  owner_url: str
  app_url: str

  def superuser(self) -> AbstractContextManager[Connection]:
    """Bypasses row-level security: fixtures only, never assertions about visibility."""
    return autocommit(self.superuser_url)

  def owner(self) -> AbstractContextManager[Connection]:
    """The schema owner, for DDL a module's migration would run. Policies apply to it too."""
    return autocommit(self.owner_url)

  def app(self) -> AbstractContextManager[Connection]:
    """The app's login with no context set: a connection that skipped the `Database` seam."""
    return autocommit(self.app_url)


def migrate(database_url: str, revision: str = "head") -> None:
  with pytest.MonkeyPatch.context() as patch:
    patch.setenv("MIGRATION_DATABASE_URL", database_url)
    command.upgrade(Config(ROOT / "alembic.ini"), revision)


def downgrade(database_url: str, revision: str = "base") -> None:
  with pytest.MonkeyPatch.context() as patch:
    patch.setenv("MIGRATION_DATABASE_URL", database_url)
    command.downgrade(Config(ROOT / "alembic.ini"), revision)


SILICO = TenantId("ten_silico")
CARBON_BANK = TenantId("ten_carbon_bank")
ALPHA = ClientPodId("pod_alpha")
BETA = ClientPodId("pod_beta")
SILICO_PODS = [
  {"id": ALPHA.value, "tenant_id": SILICO.value, "name": "Alpha"},
  {"id": BETA.value, "tenant_id": SILICO.value, "name": "Beta"},
]


def recruiter(
  *pods: ClientPodId,
  clearance: ConfidentialityTier = ConfidentialityTier.exec_band_l9,
  tenant: TenantId = SILICO,
) -> RecruiterScope:
  return RecruiterScope(tenant=tenant, pods=frozenset(pods), clearance=clearance)


@dataclass(frozen=True)
class TokenKeys:
  recruiter: SigningKey
  guest: SigningKey
