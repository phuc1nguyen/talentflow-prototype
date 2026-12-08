"""Scoped Stage 04 intake, operation receipts and screening queue.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _scope_policies(table: str, *, insert_check: str | None = None) -> None:
  scope = "app.recruiter_can_access(tenant_id, pod_id, confidentiality_tier)"
  op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
  op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
  op.execute(f"""
    CREATE POLICY recruiter_read ON {table}
      FOR SELECT TO talentflow_app USING ({scope})
  """)
  op.execute(f"GRANT SELECT ON {table} TO talentflow_app")
  if insert_check is not None:
    op.execute(f"""
      CREATE POLICY recruiter_insert ON {table}
        FOR INSERT TO talentflow_app WITH CHECK ({scope} AND ({insert_check}))
    """)
    op.execute(f"GRANT INSERT ON {table} TO talentflow_app")


def upgrade() -> None:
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

  op.execute("""
    CREATE TABLE screening_jobs (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^job_[a-z0-9][a-z0-9_]{0,63}$'),
      pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      candidate_id text NOT NULL,
      requester_id text NOT NULL CHECK (requester_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      requester_pod_ids text[] NOT NULL,
      pod_scope text GENERATED ALWAYS AS (coalesce(pod_id, '')) STORED,
      requester_clearance smallint NOT NULL CHECK (
        requester_clearance BETWEEN confidentiality_tier AND 3
      ),
      status text NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'triage')),
      attempt integer NOT NULL CHECK (attempt >= 0),
      lease_token uuid,
      lease_expires_at timestamptz,
      triage_reason text CHECK (triage_reason IN (
        'input_unavailable', 'unreadable_pdf', 'model_input_refused',
        'invalid_model_input', 'attempts_exhausted'
      )),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id, id),
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id),
      FOREIGN KEY (tenant_id, candidate_id) REFERENCES intake_cv_uploads (tenant_id, candidate_id),
      UNIQUE (tenant_id, id, requester_id, confidentiality_tier, pod_scope),
      CHECK (CASE WHEN status = 'running'
        THEN lease_token IS NOT NULL AND lease_expires_at IS NOT NULL
        ELSE lease_token IS NULL AND lease_expires_at IS NULL
      END),
      CHECK ((status = 'queued') = (attempt = 0)),
      CHECK ((status = 'triage') = (triage_reason IS NOT NULL))
    )
  """)
  op.execute("""
    CREATE INDEX screening_jobs_poll ON screening_jobs (tenant_id, pod_id, created_at, id)
      WHERE status IN ('queued', 'running')
  """)
  _scope_policies(
    "screening_jobs",
    insert_check="""
    status = 'queued'
    AND requester_pod_ids = app.pod_ids()
    AND requester_clearance = app.clearance()
    AND EXISTS (
      SELECT FROM intake_cv_uploads AS upload
      WHERE upload.tenant_id = screening_jobs.tenant_id
        AND upload.candidate_id = screening_jobs.candidate_id
        AND upload.pod_id IS NOT DISTINCT FROM screening_jobs.pod_id
        AND upload.confidentiality_tier = screening_jobs.confidentiality_tier
        AND upload.requester_id = screening_jobs.requester_id
    )
  """,
  )
  op.execute("""
    CREATE POLICY recruiter_update ON screening_jobs FOR UPDATE TO talentflow_app
      USING (app.recruiter_can_access(tenant_id, pod_id, confidentiality_tier))
      WITH CHECK (app.recruiter_can_access(tenant_id, pod_id, confidentiality_tier))
  """)
  op.execute("""
    GRANT UPDATE (status, attempt, lease_token, lease_expires_at, triage_reason)
      ON screening_jobs TO talentflow_app
  """)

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
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id),
      FOREIGN KEY (tenant_id, job_id, actor_id, confidentiality_tier, pod_scope)
        REFERENCES screening_jobs (tenant_id, id, requester_id, confidentiality_tier, pod_scope)
        DEFERRABLE INITIALLY DEFERRED
    )
  """)
  _scope_policies("intake_operations", insert_check="true")

  op.execute("""
    CREATE TABLE screening_evaluations (
      tenant_id text NOT NULL,
      job_id text NOT NULL,
      pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      candidate_id text NOT NULL,
      result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
      PRIMARY KEY (tenant_id, job_id),
      FOREIGN KEY (tenant_id, job_id) REFERENCES screening_jobs (tenant_id, id)
    )
  """)
  _scope_policies(
    "screening_evaluations",
    insert_check="""
    EXISTS (
      SELECT FROM screening_jobs AS job
      WHERE job.tenant_id = screening_evaluations.tenant_id
        AND job.id = screening_evaluations.job_id
        AND job.status = 'completed'
        AND job.candidate_id = screening_evaluations.candidate_id
        AND job.pod_id IS NOT DISTINCT FROM screening_evaluations.pod_id
        AND job.confidentiality_tier = screening_evaluations.confidentiality_tier
    )
  """,
  )


def downgrade() -> None:
  for table in (
    "screening_evaluations",
    "intake_operations",
    "screening_jobs",
    "intake_cv_uploads",
    "intake_requisitions",
  ):
    op.drop_table(table)
