"""The AI scoring switch in `tenants.ai_scoring_enabled`. Every Scope reads its own Tenant's row;
only an Admin scope may write it (migration 0006)."""

from sqlalchemy import Connection, select, update

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.tenancy.tables import tenants
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import ActorId, AdminScope, Scope, TenantId, ai_scoring_switched


def ai_scoring_enabled(connection: Connection, tenant: TenantId) -> bool:
  """Read on the caller's scoped connection, so it sees the same snapshot as the work it gates.
  A row the scope cannot read counts as off."""
  enabled = connection.scalar(
    select(tenants.c.ai_scoring_enabled).where(tenants.c.id == tenant.value)
  )
  return enabled is True


class PostgresAiScoringSwitch:
  def __init__(self, database: Database, events: EventSink) -> None:
    self._database = database
    self._events = events

  def enabled(self, scope: Scope) -> bool:
    with self._database.transaction(scope) as connection:
      return ai_scoring_enabled(connection, scope.tenant)

  def switch(self, scope: AdminScope, actor: ActorId, enabled: bool) -> bool:
    with self._database.transaction(scope) as connection:
      changed = connection.execute(
        update(tenants)
        .where(
          tenants.c.id == scope.tenant.value,
          tenants.c.ai_scoring_enabled.is_distinct_from(enabled),
        )
        .values(ai_scoring_enabled=enabled)
      ).rowcount
    if changed:
      self._events.emit(ai_scoring_switched(scope, actor, enabled))
    return changed == 1
