"""Tenancy: Tenants, Client Pods, Exclusivity Locks, the app roles and shared policy functions."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

APP_ROLES = ("talentflow_app", "talentflow_lock_reader")


def upgrade() -> None:
  # Roles belong to the cluster, not the database: every test database, and a second migration
  # racing this one, finds them already there.
  for role in APP_ROLES:
    op.execute(f"""
      DO $$
      BEGIN
        CREATE ROLE {role} NOLOGIN;
      EXCEPTION WHEN duplicate_object OR unique_violation THEN
        NULL;
      END
      $$
    """)
  # A role that existed before this migration is checked, not repaired: repairing it needs a
  # superuser.
  op.execute(f"""
    DO $$
    DECLARE
      unsafe text := (
        SELECT string_agg(rolname, ', ' ORDER BY rolname)
        FROM pg_roles
        WHERE rolname IN {APP_ROLES!r} AND (rolsuper OR rolbypassrls)
      );
    BEGIN
      IF unsafe IS NOT NULL THEN
        RAISE EXCEPTION '% must not be a superuser or have BYPASSRLS', unsafe;
      END IF;
    END
    $$
  """)

  # A table's owner can turn its row-level security off; the app must own nothing.
  op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

  op.execute("CREATE SCHEMA app")
  op.execute("GRANT USAGE ON SCHEMA app TO talentflow_app, talentflow_lock_reader")

  op.execute("""
    CREATE FUNCTION app.tenant_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.tenant_id', true), '')
  """)
  op.execute("""
    CREATE FUNCTION app.pod_ids() RETURNS text[]
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN coalesce(string_to_array(nullif(current_setting('app.pod_ids', true), ''), ','), '{}')
  """)
  op.execute("""
    CREATE FUNCTION app.clearance() RETURNS smallint
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN CASE
        WHEN current_setting('app.clearance', true) ~ '^[1-3]$'
        THEN current_setting('app.clearance', true)::smallint
      END
  """)
  op.execute("""
    CREATE FUNCTION app.shortlist_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.shortlist_id', true), '')
  """)
  op.execute("""
    CREATE FUNCTION app.within_clearance(tier smallint) RETURNS boolean
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN coalesce(tier <= app.clearance(), false)
  """)

  op.execute("""
    CREATE TABLE tenants (
      id text PRIMARY KEY CHECK (id ~ '^ten_[a-z0-9][a-z0-9_]{0,63}$'),
      name text NOT NULL,
      kind text NOT NULL CHECK (kind IN ('integrated', 'standalone'))
    )
  """)
  op.execute("""
    CREATE TABLE client_pods (
      id text PRIMARY KEY CHECK (id ~ '^pod_[a-z0-9][a-z0-9_]{0,63}$'),
      tenant_id text NOT NULL REFERENCES tenants (id),
      name text NOT NULL,
      UNIQUE (tenant_id, id)
    )
  """)
  op.execute("""
    CREATE TABLE exclusivity_locks (
      tenant_id text NOT NULL REFERENCES tenants (id),
      candidate_id text NOT NULL CHECK (candidate_id ~ '^cand_[a-z0-9][a-z0-9_]{0,63}$'),
      client_pod_id text NOT NULL,
      taken_at timestamptz NOT NULL DEFAULT now(),
      released_at timestamptz,
      PRIMARY KEY (tenant_id, candidate_id, taken_at),
      FOREIGN KEY (tenant_id, client_pod_id) REFERENCES client_pods (tenant_id, id),
      CHECK (released_at IS NULL OR released_at >= taken_at)
    )
  """)
  op.execute("""
    CREATE UNIQUE INDEX exclusivity_locks_one_holder
      ON exclusivity_locks (tenant_id, candidate_id) WHERE released_at IS NULL
  """)

  op.execute("""
    INSERT INTO tenants (id, name, kind) VALUES
      ('ten_carbon_bank', 'Carbon Bank', 'integrated'),
      ('ten_silico', 'Silico', 'standalone')
  """)

  for table in ("tenants", "client_pods", "exclusivity_locks"):
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

  op.execute("""
    CREATE POLICY current_tenant ON tenants FOR SELECT TO talentflow_app
      USING (id = app.tenant_id())
  """)
  op.execute("""
    CREATE POLICY own_pods ON client_pods FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND id = ANY (app.pod_ids()))
  """)
  op.execute("""
    CREATE POLICY own_pods ON exclusivity_locks FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND client_pod_id = ANY (app.pod_ids()))
  """)
  # The lock function runs as its own role, bound here by name. Owned by the migrator under a
  # `TO CURRENT_USER` policy, it would read no locks after an owner change and every lock would
  # vanish, failing open.
  op.execute("""
    CREATE POLICY current_tenant ON exclusivity_locks FOR SELECT TO talentflow_lock_reader
      USING (tenant_id = app.tenant_id())
  """)

  # A row scoped to an optional Client Pod: integrated Tenants hold null pods, standalone
  # Tenants hold one of the current pods.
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

  op.execute("""
    CREATE FUNCTION app.foreign_lock_taken_at(candidate_id text) RETURNS timestamptz
      LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      BEGIN ATOMIC
        SELECT min(lock.taken_at)
        FROM public.exclusivity_locks AS lock
        WHERE lock.candidate_id = foreign_lock_taken_at.candidate_id
          AND lock.tenant_id = app.tenant_id()
          AND lock.released_at IS NULL
          AND NOT (lock.client_pod_id = ANY (app.pod_ids()));
      END
  """)
  # Handing a function to another role needs SET on that role and the new owner's CREATE on the
  # schema. The membership skips INHERIT, so the migrator never picks up the reader's policy.
  op.execute("GRANT talentflow_lock_reader TO CURRENT_USER WITH INHERIT FALSE")
  op.execute("GRANT CREATE ON SCHEMA app TO talentflow_lock_reader")
  op.execute("ALTER FUNCTION app.foreign_lock_taken_at(text) OWNER TO talentflow_lock_reader")
  op.execute("REVOKE CREATE ON SCHEMA app FROM talentflow_lock_reader")
  op.execute("REVOKE EXECUTE ON FUNCTION app.foreign_lock_taken_at(text) FROM PUBLIC")
  op.execute("GRANT EXECUTE ON FUNCTION app.foreign_lock_taken_at(text) TO talentflow_app")

  op.execute("GRANT SELECT ON tenants, client_pods, exclusivity_locks TO talentflow_app")
  op.execute("GRANT SELECT ON exclusivity_locks TO talentflow_lock_reader")


def downgrade() -> None:
  # The schema goes first: its functions and the policies built on them depend on the tables.
  # The roles stay, since other databases in the cluster still grant to them.
  op.execute("DROP SCHEMA app CASCADE")
  op.execute("DROP TABLE exclusivity_locks, client_pods, tenants")
