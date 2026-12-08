"""Postgres: the one way any adapter reaches the database, a transaction scoped to a `Scope`.

`Database.transaction(scope)` sets every context setting with `set_config(..., true)` before
yielding, so they vanish at commit or rollback and a pooled connection carries nothing over. A
module's store takes a `Database` and opens one transaction per port method; it never sees the
engine. `tests/test_conventions.py` fails when code outside this file opens a connection or names
a context setting, and the app role's policies return nothing to a connection without context.
"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager

import sqlalchemy
from sqlalchemy import Connection

from talentflow.core.tenancy import (
  ActorId,
  RecruiterScope,
  ReviewerActorScope,
  Scope,
  ShortlistScope,
)

DRIVER = "postgresql+psycopg"
SCHEMES = ("postgres", "postgresql")
CONNECT_TIMEOUT_SECONDS = 5

# Every setting is written on every transaction, so a recruiter transaction can never inherit a
# shortlist id that someone set at session level on this pooled connection.
SET_CONTEXT = sqlalchemy.text(
  "SELECT set_config('app.tenant_id', :tenant_id, true),"
  " set_config('app.pod_ids', :pod_ids, true),"
  " set_config('app.clearance', :clearance, true),"
  " set_config('app.shortlist_id', :shortlist_id, true),"
  " set_config('app.actor_id', :actor_id, true),"
  " set_config('app.debrief_actor_id', :debrief_actor_id, true),"
  " set_config('app.redeeming_grant_id', :redeeming_grant_id, true)"
)
LOGIN_PERMISSIONS = sqlalchemy.text(
  """
  SELECT rolsuper OR rolbypassrls AS bypasses_rls,
    rolcanlogin AND NOT rolcreaterole AND NOT rolcreatedb AND EXISTS (
      SELECT FROM pg_roles AS app_role
      WHERE app_role.rolname = 'talentflow_app' AND pg_has_role(app_role.oid, 'USAGE')
    ) AND NOT pg_has_role(datdba, 'MEMBER')
    AND NOT EXISTS (
      SELECT FROM pg_class AS relation
      JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
      WHERE namespace.nspname IN ('public', 'app')
        AND pg_has_role(relation.relowner, 'MEMBER')
    )
    AND NOT EXISTS (
      SELECT FROM pg_roles AS role
      WHERE (role.rolsuper OR role.rolbypassrls OR role.rolcreaterole OR role.rolcreatedb
             OR role.rolname = 'talentflow_scorecard_reveal')
        AND pg_has_role(role.oid, 'MEMBER')
    ) AS is_app_login
  FROM pg_roles CROSS JOIN pg_database
  WHERE rolname = current_user AND datname = current_database()
  """
)


def sqlalchemy_url(database_url: str) -> str:
  scheme, separator, rest = database_url.partition("://")
  if not separator or scheme not in SCHEMES:
    raise ValueError(f"A database URL starts with postgres:// or postgresql://, got {scheme!r}")
  return f"{DRIVER}://{rest}"


def context_settings(scope: Scope, *, debrief_actor: ActorId | None = None) -> Mapping[str, str]:
  settings = {
    "tenant_id": scope.tenant.value,
    "pod_ids": "",
    "clearance": "",
    "shortlist_id": "",
    "actor_id": "",
    "debrief_actor_id": "",
    "redeeming_grant_id": "",
  }
  match scope:
    case RecruiterScope(pods=pods, clearance=clearance):
      settings["pod_ids"] = ",".join(sorted(pod.value for pod in pods))
      settings["clearance"] = str(clearance.value)
      if debrief_actor is not None:
        settings["debrief_actor_id"] = debrief_actor.value
    case ShortlistScope(shortlist=shortlist, redeeming_grant=grant):
      settings["shortlist_id"] = shortlist.value
      if grant is not None:
        settings["redeeming_grant_id"] = grant.value
    case ReviewerActorScope(actor=actor):
      settings["actor_id"] = actor.value
  return settings


class Database:
  def __init__(self, database_url: str) -> None:
    """`database_url` logs in as a member of `talentflow_app`, never as the schema owner.

    A login that is a superuser or has BYPASSRLS skips every policy, so it raises `ValueError`.
    """
    self._engine = sqlalchemy.create_engine(
      sqlalchemy_url(database_url),
      pool_pre_ping=True,
      isolation_level="READ COMMITTED",
      hide_parameters=True,
      connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )
    try:
      with self._engine.connect() as connection:
        bypasses, is_app_login = connection.execute(LOGIN_PERMISSIONS).one()
      if bypasses:
        raise ValueError(
          "The database login is a superuser or has BYPASSRLS, so row-level security would not"
          " apply; log in as a member of talentflow_app"
        )
      if not is_app_login:
        raise ValueError("The database login must be a non-owner member of talentflow_app")
    except Exception:
      self._engine.dispose()
      raise

  @contextmanager
  def transaction(
    self, scope: Scope, *, debrief_actor: ActorId | None = None
  ) -> Generator[Connection]:
    """One transaction with `scope`'s context set; commits on exit, rolls back on error.

    SQLAlchemy refuses any statement after an explicit `commit()` inside the block, so no
    statement can run once the context is gone. The panel debrief adapter supplies the verified
    Recruiter actor separately; all other scopes clear this setting.
    """
    with self._engine.begin() as connection:
      connection.execute(SET_CONTEXT, dict(context_settings(scope, debrief_actor=debrief_actor)))
      yield connection

  def dispose(self) -> None:
    self._engine.dispose()
