"""Track which saved publications have been replaced while preserving their content."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
  op.execute("""
    ALTER TABLE sharing_publications
      ADD COLUMN replaced_at timestamptz CHECK (replaced_at >= published_at);

    CREATE POLICY replace_publication ON sharing_publications FOR UPDATE TO talentflow_app
      USING (
        replaced_at IS NULL AND app.recruiter_can_access(
          tenant_id, client_pod_id, confidentiality_tier
        )
      )
      WITH CHECK (
        replaced_at IS NOT NULL AND app.recruiter_can_access(
          tenant_id, client_pod_id, confidentiality_tier
        )
      );
    GRANT UPDATE (replaced_at) ON sharing_publications TO talentflow_app;

    CREATE POLICY active_grant_publication ON sharing_grants
      AS RESTRICTIVE FOR INSERT TO talentflow_app
      WITH CHECK (EXISTS (
        SELECT FROM public.sharing_publications AS publication
        JOIN public.approved_shortlist_revisions AS approved
          ON approved.tenant_id = publication.tenant_id
          AND approved.source_shortlist_id = publication.source_shortlist_id
          AND approved.revision = publication.revision
        WHERE publication.tenant_id = sharing_grants.tenant_id
          AND publication.id = sharing_grants.publication_id
          AND publication.replaced_at IS NULL
          AND approved.withdrawn_at IS NULL
      ))
  """)


def downgrade() -> None:
  op.execute("""
    DROP POLICY active_grant_publication ON sharing_grants;
    REVOKE UPDATE (replaced_at) ON sharing_publications FROM talentflow_app;
    DROP POLICY replace_publication ON sharing_publications;
    ALTER TABLE sharing_publications DROP COLUMN replaced_at
  """)
