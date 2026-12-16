"""Screening: the job queue, Evaluations, Dispositions and their approvals."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

OPERATION_JOB = "intake_operations_tenant_id_job_id_actor_id_confidentialit_fkey"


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


def _append_only(table: str, read_scope: str, write_scope: str, extra_column: str | None) -> None:
  columns = "tenant_id, job_id, revision, rationale, actor_id"
  if extra_column is not None:
    columns += f", {extra_column}"
  op.execute(f"""
    ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
    ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
    CREATE POLICY recruiter_read ON {table}
      FOR SELECT TO talentflow_app USING ({read_scope});
    CREATE POLICY recruiter_insert ON {table}
      FOR INSERT TO talentflow_app WITH CHECK ({write_scope});
    GRANT SELECT, INSERT ({columns}) ON {table} TO talentflow_app
  """)


def upgrade() -> None:
  # A later migration that changes the triage reasons replaces this constraint by name.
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
      triage_reason text CONSTRAINT screening_jobs_triage_reason_check CHECK (triage_reason IN (
        'input_unavailable', 'unreadable_pdf', 'model_input_refused',
        'invalid_model_input', 'attempts_exhausted',
        'model_output_malformed', 'model_score_out_of_range', 'model_evidence_not_on_page',
        'model_unknown_criterion', 'model_unavailable'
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

  # Intake writes the receipt before the job in one transaction, so the key is deferred.
  op.execute(f"""
    ALTER TABLE intake_operations ADD CONSTRAINT {OPERATION_JOB}
      FOREIGN KEY (tenant_id, job_id, actor_id, confidentiality_tier, pod_scope)
      REFERENCES screening_jobs (tenant_id, id, requester_id, confidentiality_tier, pod_scope)
      DEFERRABLE INITIALLY DEFERRED
  """)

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

  op.execute("""
    CREATE TABLE screening_dispositions (
      tenant_id text NOT NULL,
      job_id text NOT NULL,
      revision integer NOT NULL CHECK (revision > 0),
      decision text NOT NULL CHECK (decision IN ('shortlist', 'hold')),
      rationale text NOT NULL CHECK (length(trim(rationale)) BETWEEN 1 AND 1000),
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id, job_id, revision),
      FOREIGN KEY (tenant_id, job_id) REFERENCES screening_evaluations (tenant_id, job_id)
    );

    CREATE TABLE screening_approvals (
      tenant_id text NOT NULL,
      job_id text NOT NULL,
      revision integer NOT NULL,
      rationale text NOT NULL CHECK (length(trim(rationale)) BETWEEN 1 AND 1000),
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id, job_id, revision),
      FOREIGN KEY (tenant_id, job_id, revision)
        REFERENCES screening_dispositions (tenant_id, job_id, revision)
    )
  """)
  # A disposition inherits the Evaluation's exact scope. An approval inherits its revision's.
  disposition_scope = """
    tenant_id = app.tenant_id() AND EXISTS (
      SELECT FROM screening_evaluations AS evaluation
      WHERE evaluation.tenant_id = screening_dispositions.tenant_id
        AND evaluation.job_id = screening_dispositions.job_id
    )
  """
  approval_scope = """
    tenant_id = app.tenant_id() AND EXISTS (
      SELECT FROM screening_dispositions AS disposition
      WHERE disposition.tenant_id = screening_approvals.tenant_id
        AND disposition.job_id = screening_approvals.job_id
        AND disposition.revision = screening_approvals.revision
        AND disposition.decision = 'shortlist'
    )
  """
  current_revision = """
    NOT EXISTS (
      SELECT FROM screening_dispositions AS newer
      WHERE newer.tenant_id = screening_approvals.tenant_id
        AND newer.job_id = screening_approvals.job_id
        AND newer.revision > screening_approvals.revision
    )
  """
  _append_only("screening_dispositions", disposition_scope, disposition_scope, "decision")
  _append_only(
    "screening_approvals", approval_scope, f"{approval_scope} AND {current_revision}", None
  )


def downgrade() -> None:
  op.execute(f"""
    DROP TABLE screening_approvals, screening_dispositions, screening_evaluations;
    ALTER TABLE intake_operations DROP CONSTRAINT {OPERATION_JOB};
    DROP TABLE screening_jobs
  """)
