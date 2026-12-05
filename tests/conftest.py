"""Postgres 16 for the tests, one container per run with a fresh migrated database per test, and
fresh token signing keys per run."""

import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy
from support import (
  APP_LOGIN,
  OWNER,
  PASSWORD,
  TEMPLATE,
  Cluster,
  Postgres,
  TokenKeys,
  autocommit,
  migrate,
)
from testcontainers.community.postgres import PostgresContainer

from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.postgres import Database


@pytest.fixture(scope="session")
def cluster() -> Iterator[Cluster]:
  """The owner created `talentflow_app`, so it may add members without a superuser."""
  with PostgresContainer("postgres:16", driver=None) as container:
    cluster = Cluster(container.get_connection_url())
    with autocommit(cluster.superuser_url) as superuser:
      superuser.execute(
        sqlalchemy.text(f"CREATE ROLE {OWNER} LOGIN CREATEROLE PASSWORD '{PASSWORD}'")
      )
    cluster.create_database(TEMPLATE)
    migrate(cluster.url(TEMPLATE, login=OWNER))
    with autocommit(cluster.url(TEMPLATE, login=OWNER)) as owner:
      owner.execute(
        sqlalchemy.text(
          f"CREATE ROLE {APP_LOGIN} LOGIN PASSWORD '{PASSWORD}' IN ROLE talentflow_app"
        )
      )
    yield cluster


@pytest.fixture
def postgres(cluster: Cluster) -> Postgres:
  name = f"test_{uuid.uuid4().hex}"
  cluster.create_database(name, template=TEMPLATE)
  return Postgres(
    superuser_url=cluster.url(name),
    owner_url=cluster.url(name, login=OWNER),
    app_url=cluster.url(name, login=APP_LOGIN),
  )


@pytest.fixture
def database(postgres: Postgres) -> Iterator[Database]:
  database = Database(postgres.app_url)
  yield database
  database.dispose()


@pytest.fixture(scope="session")
def token_keys() -> TokenKeys:
  return TokenKeys(recruiter=SigningKey(), guest=SigningKey())
