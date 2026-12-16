"""Intake: Requisitions, scoped CV uploads, operation receipts and the recruiter scope check."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _scope_policies(table: str, *, insert_check: str) -> None:
  scope = "app.recruiter_can_access(tenant_id, pod_id, confidentiality_tier)"
  op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
  op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
  op.execute(f"""
    CREATE POLICY recruiter_read ON {table}
      FOR SELECT TO talentflow_app USING ({scope})
  """)
  op.execute(f"GRANT SELECT ON {table} TO talentflow_app")
  op.execute(f"""
    CREATE POLICY recruiter_insert ON {table}
      FOR INSERT TO talentflow_app WITH CHECK ({scope} AND ({insert_check}))
  """)
  op.execute(f"GRANT INSERT ON {table} TO talentflow_app")


def upgrade() -> None:
  # The first module to scope rows creates this check; every later module reuses it.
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
    CREATE TABLE intake_requisitions (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^req_[a-z0-9][a-z0-9_]{0,63}$'),
      pod_id text,
      title text NOT NULL CHECK (length(title) > 0),
      policy_version text NOT NULL CHECK (length(policy_version) > 0),
      criteria jsonb NOT NULL CHECK (jsonb_typeof(criteria) = 'array'),
      PRIMARY KEY (tenant_id, id),
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id)
    )
  """)
  op.execute("ALTER TABLE intake_requisitions ENABLE ROW LEVEL SECURITY")
  op.execute("ALTER TABLE intake_requisitions FORCE ROW LEVEL SECURITY")
  op.execute("""
    CREATE POLICY recruiter_read ON intake_requisitions FOR SELECT TO talentflow_app
      USING (app.recruiter_can_access(tenant_id, pod_id, 1::smallint))
  """)
  op.execute("GRANT SELECT ON intake_requisitions TO talentflow_app")

  op.execute("""
    CREATE TABLE intake_cv_uploads (
      tenant_id text NOT NULL REFERENCES tenants (id),
      candidate_id text NOT NULL CHECK (candidate_id ~ '^cand_[a-z0-9][a-z0-9_]{0,63}$'),
      pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      requisition_id text NOT NULL,
      requester_id text NOT NULL CHECK (requester_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      filename text NOT NULL CHECK (length(filename) BETWEEN 5 AND 255),
      content bytea NOT NULL CHECK (
        octet_length(content) BETWEEN 5 AND 10485760
        AND substring(content FROM 1 FOR 5) = convert_to('%PDF-', 'UTF8')
      ),
      family_name text NOT NULL CHECK (length(family_name) BETWEEN 1 AND 100),
      middle_name text NOT NULL CHECK (length(middle_name) <= 100),
      given_name text NOT NULL CHECK (length(given_name) BETWEEN 1 AND 100),
      family_accent_free text NOT NULL CHECK (length(family_accent_free) > 0),
      middle_accent_free text NOT NULL,
      given_accent_free text NOT NULL CHECK (length(given_accent_free) > 0),
      pdpa_consent_ts timestamptz NOT NULL CHECK (isfinite(pdpa_consent_ts)),
      policy_version text NOT NULL,
      criteria jsonb NOT NULL CHECK (jsonb_typeof(criteria) = 'array'),
      clearance_marker text CHECK (clearance_marker IS NULL OR confidentiality_tier = 3),
      PRIMARY KEY (tenant_id, candidate_id),
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id),
      FOREIGN KEY (tenant_id, requisition_id) REFERENCES intake_requisitions (tenant_id, id)
    )
  """)
  _scope_policies(
    "intake_cv_uploads",
    insert_check="""
    EXISTS (
      SELECT FROM intake_requisitions AS requisition
      WHERE requisition.tenant_id = intake_cv_uploads.tenant_id
        AND requisition.id = intake_cv_uploads.requisition_id
        AND requisition.pod_id IS NOT DISTINCT FROM intake_cv_uploads.pod_id
        AND requisition.policy_version = intake_cv_uploads.policy_version
        AND requisition.criteria = intake_cv_uploads.criteria
    )
  """,
  )

  # Screening adds the foreign key to the job each receipt enqueued, once its table exists.
  op.execute("""
    CREATE TABLE intake_operations (
      tenant_id text NOT NULL REFERENCES tenants (id),
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      operation_key text NOT NULL CHECK (operation_key ~ '^[0-9a-f]{32}$'),
      pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
      job_id text NOT NULL,
      pod_scope text GENERATED ALWAYS AS (coalesce(pod_id, '')) STORED,
      PRIMARY KEY (tenant_id, actor_id, operation_key),
      UNIQUE (tenant_id, job_id),
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id)
    )
  """)
  _scope_policies("intake_operations", insert_check="true")


def downgrade() -> None:
  op.execute("DROP TABLE intake_operations, intake_cv_uploads, intake_requisitions")
  op.execute("DROP FUNCTION app.recruiter_can_access(text, text, smallint)")
