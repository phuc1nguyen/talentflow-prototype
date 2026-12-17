"""Scorecards: a Panel keeps its New Panel form's operation key, so a resent form is one Panel."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
  # The volatile default fills any existing row during the rewrite, which row-level security
  # does not filter, and is dropped so every new Panel must name its own key.
  op.execute("""
    ALTER TABLE scorecard_panels
      ADD COLUMN operation_key text NOT NULL DEFAULT md5(random()::text)
        CHECK (operation_key ~ '^[0-9a-f]{32}$'),
      ADD UNIQUE (tenant_id, owner_actor_id, operation_key);
    ALTER TABLE scorecard_panels ALTER COLUMN operation_key DROP DEFAULT
  """)


def downgrade() -> None:
  op.execute("ALTER TABLE scorecard_panels DROP COLUMN operation_key")
