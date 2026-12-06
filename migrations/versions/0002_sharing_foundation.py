"""Install scoped approved Shortlist and publication storage."""

from alembic import op

from migrations.bp03_projection import downgrade_projection, upgrade_projection
from migrations.bp03_sharing import downgrade_sharing, upgrade_sharing

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
  op.execute("""
    CREATE FUNCTION app.actor_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.actor_id', true), '')
  """)
  op.execute("""
    CREATE FUNCTION app.redeeming_grant_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.redeeming_grant_id', true), '')
  """)
  op.execute("""
    CREATE FUNCTION app.recruiter_can_access(tenant text, pod text, tier smallint) RETURNS boolean
      LANGUAGE sql STABLE PARALLEL SAFE
      SET search_path = pg_catalog, pg_temp
      RETURN tenant = app.tenant_id() AND app.clearance() IS NOT NULL
        AND app.within_clearance(tier)
        AND EXISTS (
          SELECT FROM public.tenants AS scope_tenant
          WHERE scope_tenant.id = tenant AND (
            (scope_tenant.kind = 'integrated' AND pod IS NULL)
            OR (scope_tenant.kind = 'standalone' AND pod = ANY (app.pod_ids()))
          )
        )
  """)
  upgrade_projection()
  upgrade_sharing()


def downgrade() -> None:
  downgrade_sharing()
  downgrade_projection()
  op.execute("DROP FUNCTION app.recruiter_can_access(text, text, smallint)")
  op.execute("DROP FUNCTION app.redeeming_grant_id()")
  op.execute("DROP FUNCTION app.actor_id()")
