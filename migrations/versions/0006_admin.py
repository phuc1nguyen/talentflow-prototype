"""Admin: the per-Tenant AI scoring switch, the Admin context, and the Admin's queue policies."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

REASONS_BEFORE = """
  'input_unavailable', 'unreadable_pdf', 'model_input_refused',
  'invalid_model_input', 'attempts_exhausted',
  'model_output_malformed', 'model_score_out_of_range', 'model_evidence_not_on_page',
  'model_unknown_criterion', 'model_unavailable'
"""
# `RETRYABLE` in core/screening/queue.py; a test checks the two agree.
RETRYABLE = "'ai_disabled', 'model_unavailable', 'attempts_exhausted'"
ADMIN = "tenant_id = app.tenant_id() AND app.is_admin()"


def _triage_reasons(reasons: str) -> None:
  op.execute(f"""
    ALTER TABLE screening_jobs
      DROP CONSTRAINT screening_jobs_triage_reason_check,
      ADD CONSTRAINT screening_jobs_triage_reason_check CHECK (triage_reason IN ({reasons}))
  """)


def upgrade() -> None:
  op.execute("""
    CREATE FUNCTION app.is_admin() RETURNS boolean
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN coalesce(current_setting('app.admin', true) = 'true', false)
  """)

  op.execute("ALTER TABLE tenants ADD COLUMN ai_scoring_enabled boolean NOT NULL DEFAULT true")
  op.execute("""
    CREATE POLICY admin_switch ON tenants FOR UPDATE TO talentflow_app
      USING (id = app.tenant_id() AND app.is_admin())
      WITH CHECK (id = app.tenant_id() AND app.is_admin())
  """)
  op.execute("GRANT UPDATE (ai_scoring_enabled) ON tenants TO talentflow_app")

  _triage_reasons(f"{REASONS_BEFORE}, 'ai_disabled'")
  # An Admin scope has no Client Pods and no Clearance, so every Candidate, CV upload, Evaluation
  # and Disposition policy already hides those rows from it; only the job rows open up.
  op.execute(f"""
    CREATE POLICY admin_read ON screening_jobs FOR SELECT TO talentflow_app USING ({ADMIN})
  """)
  op.execute(f"""
    CREATE POLICY admin_retry ON screening_jobs FOR UPDATE TO talentflow_app
      USING ({ADMIN} AND status = 'triage' AND triage_reason IN ({RETRYABLE}))
      WITH CHECK ({ADMIN} AND status = 'queued' AND attempt = 0 AND triage_reason IS NULL)
  """)


def downgrade() -> None:
  op.execute("DROP POLICY admin_retry ON screening_jobs")
  op.execute("DROP POLICY admin_read ON screening_jobs")
  _triage_reasons(REASONS_BEFORE)
  op.execute("DROP POLICY admin_switch ON tenants")
  op.execute("ALTER TABLE tenants DROP COLUMN ai_scoring_enabled")
  op.execute("DROP FUNCTION app.is_admin()")
