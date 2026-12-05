"""Postgres: the one way any adapter reaches the database, a transaction scoped to a `Scope`.

`Database.transaction(scope)` sets all four context settings with `set_config(..., true)` before
yielding, so they vanish at commit or rollback and a pooled connection carries nothing over. A
module's store takes a `Database` and opens one transaction per port method; it never sees the
engine. `tests/test_conventions.py` fails when code outside this file opens a connection or names
a context setting, and the app role's policies return nothing to a connection without context.
"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager

import sqlalchemy
from sqlalchemy import Connection

from talentflow.core.tenancy import RecruiterScope, Scope, ShortlistScope

DRIVER = "postgresql+psycopg"
SCHEMES = ("postgres", "postgresql")
CONNECT_TIMEOUT_SECONDS = 5

# Every setting is written on every transaction, so a recruiter transaction can never inherit a
# shortlist id that someone set at session level on this pooled connection.
SET_CONTEXT = sqlalchemy.text(
  "SELECT set_config('app.tenant_id', :tenant_id, true),"
  " set_config('app.pod_ids', :pod_ids, true),"
  " set_config('app.clearance', :clearance, true),"
  " set_config('app.shortlist_id', :shortlist_id, true)"
)
BYPASSES_ROW_LEVEL_SECURITY = sqlalchemy.text(
  "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
)


def sqlalchemy_url(database_url: str) -> str:
  """`postgres://` or `postgresql://` as SQLAlchemy's psycopg 3 URL."""
  scheme, separator, rest = database_url.partition("://")
  if not separator or scheme not in SCHEMES:
    raise ValueError(f"A database URL starts with postgres:// or postgresql://, got {scheme!r}")
  return f"{DRIVER}://{rest}"


def context_settings(scope: Scope) -> Mapping[str, str]:
  """The four `app.*` settings for a Scope; a setting the Scope does not grant is `''`.

  `''` and an unset setting read the same to the policies: nothing. Pods are comma-joined, sorted
  so equal Scopes set equal strings; a stored id never contains a comma.
  """
  match scope:
    case RecruiterScope(tenant=tenant, pods=pods, clearance=clearance):
      return {
        "tenant_id": tenant.value,
        "pod_ids": ",".join(sorted(pod.value for pod in pods)),
        "clearance": str(clearance.value),
        "shortlist_id": "",
      }
    case ShortlistScope(tenant=tenant, shortlist=shortlist):
      return {
        "tenant_id": tenant.value,
        "pod_ids": "",
        "clearance": "",
        "shortlist_id": shortlist.value,
      }


class Database:
  """The engine behind a private attribute; `transaction` is the whole public surface."""

  def __init__(self, database_url: str) -> None:
    """`database_url` logs in as a member of `talentflow_app`, never as the schema owner.

    A login that is a superuser or has BYPASSRLS skips every policy, so it raises `ValueError`.
    """
    self._engine = sqlalchemy.create_engine(
      sqlalchemy_url(database_url),
      pool_pre_ping=True,
      connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )
    with self._engine.connect() as connection:
      bypasses = connection.execute(BYPASSES_ROW_LEVEL_SECURITY).scalar_one()
    if bypasses:
      self._engine.dispose()
      raise ValueError(
        "The database login is a superuser or has BYPASSRLS, so row-level security would not"
        " apply; log in as a member of talentflow_app"
      )

  @contextmanager
  def transaction(self, scope: Scope) -> Generator[Connection]:
    """One transaction with `scope`'s context set; commits on exit, rolls back on error.

    SQLAlchemy refuses any statement after an explicit `commit()` inside the block, so no
    statement can run once the context is gone.
    """
    with self._engine.begin() as connection:
      connection.execute(SET_CONTEXT, dict(context_settings(scope)))
      yield connection

  def dispose(self) -> None:
    self._engine.dispose()
