"""Manual-triage reasons for an unusable or unavailable model result.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

_REASONS = (
  "input_unavailable",
  "unreadable_pdf",
  "model_input_refused",
  "invalid_model_input",
  "attempts_exhausted",
)
_MODEL_REASONS = (
  "model_output_malformed",
  "model_score_out_of_range",
  "model_evidence_not_on_page",
  "model_unknown_criterion",
  "model_unavailable",
)


def _allow(reasons: tuple[str, ...]) -> None:
  values = ", ".join(f"'{reason}'" for reason in reasons)
  op.execute(f"""
    ALTER TABLE screening_jobs DROP CONSTRAINT screening_jobs_triage_reason_check;
    ALTER TABLE screening_jobs ADD CONSTRAINT screening_jobs_triage_reason_check
      CHECK (triage_reason IN ({values}));
  """)


def upgrade() -> None:
  _allow(_REASONS + _MODEL_REASONS)


def downgrade() -> None:
  _allow(_REASONS)
