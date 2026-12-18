"""Screening: the `model_no_evidence` triage reason, which an Admin may retry."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

REASONS_BEFORE = """
  'input_unavailable', 'unreadable_pdf', 'model_input_refused',
  'invalid_model_input', 'attempts_exhausted',
  'model_output_malformed', 'model_score_out_of_range', 'model_evidence_not_on_page',
  'model_unknown_criterion', 'model_unavailable', 'ai_disabled', 'hidden_text'
"""
RETRYABLE_BEFORE = "'ai_disabled', 'model_unavailable', 'attempts_exhausted'"
# `RETRYABLE` in core/screening/queue.py; a test checks the two agree.
RETRYABLE = f"{RETRYABLE_BEFORE}, 'model_no_evidence'"
ADMIN = "tenant_id = app.tenant_id() AND app.is_admin()"


def _triage_reasons(reasons: str) -> None:
  op.execute(f"""
    ALTER TABLE screening_jobs
      DROP CONSTRAINT screening_jobs_triage_reason_check,
      ADD CONSTRAINT screening_jobs_triage_reason_check CHECK (triage_reason IN ({reasons}))
  """)


def _admin_retry(reasons: str) -> None:
  op.execute("DROP POLICY admin_retry ON screening_jobs")
  op.execute(f"""
    CREATE POLICY admin_retry ON screening_jobs FOR UPDATE TO talentflow_app
      USING ({ADMIN} AND status = 'triage' AND triage_reason IN ({reasons}))
      WITH CHECK ({ADMIN} AND status = 'queued' AND attempt = 0 AND triage_reason IS NULL)
  """)


def upgrade() -> None:
  _triage_reasons(f"{REASONS_BEFORE}, 'model_no_evidence'")
  _admin_retry(RETRYABLE)


def downgrade() -> None:
  _admin_retry(RETRYABLE_BEFORE)
  _triage_reasons(REASONS_BEFORE)
