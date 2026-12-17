"""Screening: the `hidden_text` triage reason, for a CV whose PDF hides text from its reader."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

REASONS_BEFORE = """
  'input_unavailable', 'unreadable_pdf', 'model_input_refused',
  'invalid_model_input', 'attempts_exhausted',
  'model_output_malformed', 'model_score_out_of_range', 'model_evidence_not_on_page',
  'model_unknown_criterion', 'model_unavailable', 'ai_disabled'
"""


def _triage_reasons(reasons: str) -> None:
  op.execute(f"""
    ALTER TABLE screening_jobs
      DROP CONSTRAINT screening_jobs_triage_reason_check,
      ADD CONSTRAINT screening_jobs_triage_reason_check CHECK (triage_reason IN ({reasons}))
  """)


def upgrade() -> None:
  _triage_reasons(f"{REASONS_BEFORE}, 'hidden_text'")


def downgrade() -> None:
  _triage_reasons(REASONS_BEFORE)
