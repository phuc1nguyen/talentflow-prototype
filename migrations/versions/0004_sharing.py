"""Sharing: the approved Shortlist projection, publications, guest grants and read sessions."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

RECRUITER = "app.recruiter_can_access(tenant_id, client_pod_id, confidentiality_tier)"


def upgrade() -> None:
  op.execute("""
    CREATE FUNCTION app.redeeming_grant_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.redeeming_grant_id', true), '')
  """)

  # The shortlists adapter writes this projection from a Screening approval.
  op.execute("""
    CREATE TABLE approved_shortlist_revisions (
      tenant_id text NOT NULL REFERENCES tenants(id),
      source_shortlist_id text NOT NULL
        CHECK (source_shortlist_id ~ '^ssl_[a-z0-9][a-z0-9_]{0,63}$'),
      revision integer NOT NULL CHECK (revision > 0),
      client_pod_id text,
      requisition_id text NOT NULL CHECK (requisition_id ~ '^req_[a-z0-9][a-z0-9_]{0,63}$'),
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      approved_at timestamptz NOT NULL,
      approved_by_actor_id text NOT NULL
        CHECK (approved_by_actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      redaction_profile text NOT NULL CHECK (redaction_profile = 'guest'),
      redaction_version text NOT NULL CHECK (length(redaction_version) > 0),
      candidates jsonb NOT NULL
        CHECK (jsonb_typeof(candidates) = 'array' AND candidates <> '[]'::jsonb),
      withdrawn_at timestamptz CHECK (withdrawn_at >= approved_at),
      PRIMARY KEY (tenant_id, source_shortlist_id, revision),
      FOREIGN KEY (tenant_id, client_pod_id) REFERENCES client_pods(tenant_id, id)
    )
  """)
  op.execute("ALTER TABLE approved_shortlist_revisions ENABLE ROW LEVEL SECURITY")
  op.execute("ALTER TABLE approved_shortlist_revisions FORCE ROW LEVEL SECURITY")
  op.execute(f"""
    CREATE POLICY scoped_read ON approved_shortlist_revisions FOR SELECT TO talentflow_app
      USING ({RECRUITER})
  """)
  op.execute(f"""
    CREATE POLICY scoped_insert ON approved_shortlist_revisions FOR INSERT TO talentflow_app
      WITH CHECK ({RECRUITER})
  """)
  op.execute(f"""
    CREATE POLICY scoped_withdrawal ON approved_shortlist_revisions FOR UPDATE TO talentflow_app
      USING ({RECRUITER} AND withdrawn_at IS NULL)
      WITH CHECK ({RECRUITER} AND withdrawn_at IS NOT NULL)
  """)
  op.execute("GRANT SELECT, INSERT ON approved_shortlist_revisions TO talentflow_app")
  # A row lock also needs UPDATE privilege on a column. Only withdrawal can change.
  op.execute("GRANT UPDATE (withdrawn_at) ON approved_shortlist_revisions TO talentflow_app")

  op.execute("""
    CREATE TABLE sharing_publications (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^shl_[a-z0-9][a-z0-9_]{0,63}$'),
      source_shortlist_id text NOT NULL,
      revision integer NOT NULL,
      client_pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      published_by_actor_id text NOT NULL
        CHECK (published_by_actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      published_at timestamptz NOT NULL,
      packet jsonb NOT NULL CHECK (jsonb_typeof(packet) = 'array'),
      replaced_at timestamptz CHECK (replaced_at >= published_at),
      PRIMARY KEY (tenant_id, id),
      UNIQUE (tenant_id, source_shortlist_id, revision),
      FOREIGN KEY (tenant_id, source_shortlist_id, revision)
        REFERENCES approved_shortlist_revisions (tenant_id, source_shortlist_id, revision),
      FOREIGN KEY (tenant_id, client_pod_id) REFERENCES client_pods (tenant_id, id)
    );

    CREATE TABLE sharing_grants (
      tenant_id text NOT NULL,
      publication_id text NOT NULL,
      id text NOT NULL CHECK (id ~ '^grl_[a-z0-9][a-z0-9_]{0,63}$'),
      issued_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      redeemed_at timestamptz,
      revoked_at timestamptz,
      PRIMARY KEY (tenant_id, publication_id, id),
      FOREIGN KEY (tenant_id, publication_id) REFERENCES sharing_publications (tenant_id, id),
      CHECK (expires_at > issued_at AND expires_at <= issued_at + interval '72 hours'),
      CHECK (redeemed_at IS NULL OR redeemed_at BETWEEN issued_at AND expires_at),
      CHECK (revoked_at IS NULL OR revoked_at >= coalesce(redeemed_at, issued_at))
    );

    CREATE UNIQUE INDEX sharing_one_unrevoked_grant
      ON sharing_grants (tenant_id, publication_id) WHERE revoked_at IS NULL;

    CREATE TABLE sharing_read_sessions (
      tenant_id text NOT NULL,
      publication_id text NOT NULL,
      grant_id text NOT NULL,
      handle_hash text NOT NULL CHECK (handle_hash ~ '^[0-9a-f]{64}$'),
      expires_at timestamptz NOT NULL,
      PRIMARY KEY (tenant_id, publication_id, handle_hash),
      UNIQUE (tenant_id, publication_id, grant_id),
      FOREIGN KEY (tenant_id, publication_id, grant_id)
        REFERENCES sharing_grants (tenant_id, publication_id, id)
    );

    CREATE TABLE sharing_operations (
      tenant_id text NOT NULL,
      publication_id text NOT NULL,
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      operation_key_hash text NOT NULL CHECK (operation_key_hash ~ '^[0-9a-f]{64}$'),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
      grant_id text NOT NULL,
      PRIMARY KEY (tenant_id, actor_id, operation_key_hash),
      FOREIGN KEY (tenant_id, publication_id, grant_id)
        REFERENCES sharing_grants (tenant_id, publication_id, id)
    )
  """)

  for table in (
    "sharing_publications",
    "sharing_grants",
    "sharing_read_sessions",
    "sharing_operations",
  ):
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

  op.execute("""
    CREATE POLICY recruiter_publication ON sharing_publications FOR SELECT TO talentflow_app
      USING (app.recruiter_can_access(tenant_id, client_pod_id, confidentiality_tier));
    CREATE POLICY guest_publication ON sharing_publications FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND id = app.shortlist_id());
    CREATE POLICY new_publication ON sharing_publications FOR INSERT TO talentflow_app
      WITH CHECK (
        app.recruiter_can_access(tenant_id, client_pod_id, confidentiality_tier)
        AND EXISTS (
          SELECT FROM approved_shortlist_revisions AS approved
          WHERE approved.tenant_id = sharing_publications.tenant_id
            AND approved.source_shortlist_id = sharing_publications.source_shortlist_id
            AND approved.revision = sharing_publications.revision
            AND approved.client_pod_id IS NOT DISTINCT FROM sharing_publications.client_pod_id
            AND approved.confidentiality_tier = sharing_publications.confidentiality_tier
            AND approved.withdrawn_at IS NULL
            AND sharing_publications.packet = (
              SELECT jsonb_agg(
                jsonb_build_object('label', candidate -> 'label', 'pages', candidate -> 'pages')
                ORDER BY position
              )
              FROM jsonb_array_elements(approved.candidates)
                WITH ORDINALITY AS entry(candidate, position)
            )
        )
      );

    CREATE FUNCTION app.visible_publication(tenant text, publication text) RETURNS boolean
      LANGUAGE sql STABLE PARALLEL SAFE
      SET search_path = pg_catalog, pg_temp
      RETURN EXISTS (
        SELECT FROM public.sharing_publications AS packet
        WHERE packet.tenant_id = tenant AND packet.id = publication
      );

    CREATE POLICY visible_grants ON sharing_grants FOR SELECT TO talentflow_app
      USING (app.visible_publication(tenant_id, publication_id));
    CREATE POLICY new_grant ON sharing_grants FOR INSERT TO talentflow_app
      WITH CHECK (app.clearance() IS NOT NULL AND redeemed_at IS NULL AND revoked_at IS NULL
        AND app.visible_publication(tenant_id, publication_id));
    CREATE POLICY revoke_grant ON sharing_grants FOR UPDATE TO talentflow_app
      USING (app.clearance() IS NOT NULL AND revoked_at IS NULL
        AND app.visible_publication(tenant_id, publication_id))
      WITH CHECK (app.clearance() IS NOT NULL AND revoked_at IS NOT NULL
        AND app.visible_publication(tenant_id, publication_id));
    CREATE POLICY redeem_grant ON sharing_grants FOR UPDATE TO talentflow_app
      USING (tenant_id = app.tenant_id() AND publication_id = app.shortlist_id()
        AND id = app.redeeming_grant_id() AND revoked_at IS NULL AND redeemed_at IS NULL
        AND expires_at > CURRENT_TIMESTAMP)
      WITH CHECK (tenant_id = app.tenant_id() AND publication_id = app.shortlist_id()
        AND id = app.redeeming_grant_id() AND revoked_at IS NULL
        AND redeemed_at IS NOT NULL AND redeemed_at <= CURRENT_TIMESTAMP);

    CREATE FUNCTION app.guard_grant_update() RETURNS trigger LANGUAGE plpgsql
      SET search_path = pg_catalog, pg_temp
      AS $$
      BEGIN
        IF app.shortlist_id() IS NULL AND NEW.redeemed_at IS DISTINCT FROM OLD.redeemed_at THEN
          RAISE EXCEPTION 'only the scoped guest can redeem a grant' USING ERRCODE = '42501';
        END IF;
        RETURN NEW;
      END
      $$;
    CREATE TRIGGER sharing_grant_update BEFORE UPDATE ON sharing_grants
      FOR EACH ROW EXECUTE FUNCTION app.guard_grant_update();

    CREATE POLICY active_guest_sessions ON sharing_read_sessions FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND publication_id = app.shortlist_id()
        AND expires_at > CURRENT_TIMESTAMP AND EXISTS (
          SELECT FROM sharing_grants AS grant_row
          WHERE grant_row.tenant_id = sharing_read_sessions.tenant_id
            AND grant_row.publication_id = sharing_read_sessions.publication_id
            AND grant_row.id = sharing_read_sessions.grant_id AND grant_row.revoked_at IS NULL
            AND grant_row.redeemed_at IS NOT NULL AND grant_row.expires_at > CURRENT_TIMESTAMP
        ));
    CREATE POLICY new_guest_session ON sharing_read_sessions FOR INSERT TO talentflow_app
      WITH CHECK (tenant_id = app.tenant_id() AND publication_id = app.shortlist_id()
        AND grant_id = app.redeeming_grant_id() AND expires_at > CURRENT_TIMESTAMP
        AND expires_at <= CURRENT_TIMESTAMP + interval '15 minutes' AND EXISTS (
          SELECT FROM sharing_grants AS grant_row
          WHERE grant_row.tenant_id = sharing_read_sessions.tenant_id
            AND grant_row.publication_id = sharing_read_sessions.publication_id
            AND grant_row.id = sharing_read_sessions.grant_id AND grant_row.revoked_at IS NULL
            AND grant_row.redeemed_at IS NOT NULL
            AND sharing_read_sessions.expires_at <= grant_row.expires_at
        ));

    CREATE POLICY recruiter_operations ON sharing_operations FOR SELECT TO talentflow_app
      USING (app.clearance() IS NOT NULL AND app.visible_publication(tenant_id, publication_id));
    CREATE POLICY new_operation ON sharing_operations FOR INSERT TO talentflow_app
      WITH CHECK (
        app.clearance() IS NOT NULL AND app.visible_publication(tenant_id, publication_id)
      );

    GRANT SELECT, INSERT ON sharing_publications, sharing_grants, sharing_read_sessions,
      sharing_operations TO talentflow_app;
    GRANT UPDATE (redeemed_at, revoked_at) ON sharing_grants TO talentflow_app;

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
  op.execute("DROP TABLE sharing_operations, sharing_read_sessions, sharing_grants")
  op.execute("DROP FUNCTION app.guard_grant_update()")
  op.execute("DROP FUNCTION app.visible_publication(text, text)")
  op.execute("DROP TABLE sharing_publications, approved_shortlist_revisions")
  op.execute("DROP FUNCTION app.redeeming_grant_id()")
