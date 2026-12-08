"""Scoped recruiter Disposition revisions and their explicit approvals.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
  op.execute("""
    ALTER TABLE intake_cv_uploads ADD COLUMN clearance_marker text
      CHECK (clearance_marker IS NULL OR confidentiality_tier = 3);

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


def downgrade() -> None:
  op.drop_table("screening_approvals")
  op.drop_table("screening_dispositions")
  op.drop_column("intake_cv_uploads", "clearance_marker")
