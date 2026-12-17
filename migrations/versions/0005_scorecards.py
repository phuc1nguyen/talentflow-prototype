"""Scorecards: Rubrics, blind Panels, their scorecard grants, Scorecards and Debriefs."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

PANEL_ROLE = "talentflow_panel_reader"
RECRUITER = "app.recruiter_can_access(tenant_id, client_pod_id, confidentiality_tier)"
OWN_ASSIGNMENT = "tenant_id = app.tenant_id() AND assignment_id = app.assignment_id()"
FUNCTIONS = (
  "app.scorecard_assignment_panel()",
  "app.scorecard_revealed_at(text, text)",
  "app.scorecard_assignment_count(text, text)",
)


def _create_panel_role() -> None:
  # Roles are cluster-wide. A second database may already have the role.
  op.execute(f"""
    DO $$
    BEGIN
      CREATE ROLE {PANEL_ROLE} NOLOGIN NOINHERIT;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL;
    END
    $$
  """)
  op.execute(f"""
    DO $$
    BEGIN
      IF EXISTS (
        SELECT FROM pg_catalog.pg_roles AS role
        WHERE role.rolname = '{PANEL_ROLE}' AND (
          role.rolcanlogin OR role.rolsuper OR role.rolbypassrls OR role.rolcreaterole
          OR role.rolcreatedb OR role.rolreplication OR EXISTS (
            SELECT FROM pg_catalog.pg_auth_members AS membership
            WHERE membership.member = role.oid
          )
        )
      ) OR pg_catalog.pg_has_role('talentflow_app', '{PANEL_ROLE}', 'MEMBER') THEN
        RAISE EXCEPTION '{PANEL_ROLE} must be an isolated, non-login panel role';
      END IF;
    END
    $$
  """)


def upgrade() -> None:
  _create_panel_role()
  op.execute("""
    CREATE FUNCTION app.assignment_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.assignment_id', true), '')
  """)

  op.execute("""
    CREATE TABLE scorecard_rubrics (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^rub_[a-z0-9][a-z0-9_]{0,63}$'),
      revision integer NOT NULL CHECK (revision > 0),
      requisition_id text NOT NULL CHECK (requisition_id ~ '^req_[a-z0-9][a-z0-9_]{0,63}$'),
      criteria jsonb NOT NULL
        CHECK (jsonb_typeof(criteria) = 'array' AND criteria <> '[]'::jsonb),
      created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, id, revision),
      UNIQUE (tenant_id, requisition_id, revision),
      UNIQUE (tenant_id, id, revision, requisition_id)
    );

    CREATE TABLE scorecard_panels (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^pan_[a-z0-9][a-z0-9_]{0,63}$'),
      requisition_id text NOT NULL,
      candidate_id text NOT NULL CHECK (candidate_id ~ '^cand_[a-z0-9][a-z0-9_]{0,63}$'),
      client_pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      source_shortlist_id text NOT NULL
        CHECK (source_shortlist_id ~ '^ssl_[a-z0-9][a-z0-9_]{0,63}$'),
      shortlist_revision integer NOT NULL CHECK (shortlist_revision > 0),
      candidate_label text NOT NULL CHECK (length(candidate_label) > 0),
      pages jsonb NOT NULL CHECK (jsonb_typeof(pages) = 'array'),
      rubric_id text NOT NULL,
      rubric_revision integer NOT NULL,
      owner_actor_id text NOT NULL CHECK (owner_actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      created_at timestamptz NOT NULL,
      closed_at timestamptz CHECK (closed_at >= created_at),
      operation_key text NOT NULL CHECK (operation_key ~ '^[0-9a-f]{32}$'),
      PRIMARY KEY (tenant_id, id),
      UNIQUE (tenant_id, owner_actor_id, operation_key),
      UNIQUE (tenant_id, id, rubric_id, rubric_revision),
      FOREIGN KEY (tenant_id, client_pod_id) REFERENCES client_pods (tenant_id, id),
      -- The Rubric is the Panel's own Requisition's.
      FOREIGN KEY (tenant_id, rubric_id, rubric_revision, requisition_id)
        REFERENCES scorecard_rubrics (tenant_id, id, revision, requisition_id)
    );

    -- A scorecard grant: its id is the guest token's `jti`.
    CREATE TABLE scorecard_assignments (
      tenant_id text NOT NULL,
      id text NOT NULL CHECK (id ~ '^asg_[a-z0-9][a-z0-9_]{0,63}$'),
      panel_id text NOT NULL,
      reviewer_label text NOT NULL CHECK (char_length(reviewer_label) BETWEEN 1 AND 80),
      issued_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      PRIMARY KEY (tenant_id, id),
      UNIQUE (tenant_id, panel_id, id),
      UNIQUE (tenant_id, panel_id, reviewer_label),
      FOREIGN KEY (tenant_id, panel_id) REFERENCES scorecard_panels (tenant_id, id),
      CHECK (expires_at > issued_at AND expires_at <= issued_at + interval '72 hours')
    );

    CREATE TABLE scorecard_submissions (
      tenant_id text NOT NULL,
      assignment_id text NOT NULL,
      panel_id text NOT NULL,
      rubric_id text NOT NULL,
      rubric_revision integer NOT NULL,
      submitted_at timestamptz NOT NULL,
      PRIMARY KEY (tenant_id, assignment_id),
      UNIQUE (tenant_id, panel_id, assignment_id),
      FOREIGN KEY (tenant_id, panel_id, assignment_id)
        REFERENCES scorecard_assignments (tenant_id, panel_id, id),
      FOREIGN KEY (tenant_id, panel_id, rubric_id, rubric_revision)
        REFERENCES scorecard_panels (tenant_id, id, rubric_id, rubric_revision)
    );

    CREATE TABLE scorecard_ratings (
      tenant_id text NOT NULL,
      panel_id text NOT NULL,
      assignment_id text NOT NULL,
      criterion_key text NOT NULL,
      rating smallint NOT NULL CHECK (rating BETWEEN 1 AND 5),
      reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000),
      PRIMARY KEY (tenant_id, assignment_id, criterion_key),
      FOREIGN KEY (tenant_id, panel_id, assignment_id)
        REFERENCES scorecard_submissions (tenant_id, panel_id, assignment_id)
    );

    -- Append-only. One first Debrief per Panel, and each is superseded at most once, by a
    -- Debrief of the same Panel, so the trail is one chain whose unsuperseded end is current.
    CREATE TABLE scorecard_debriefs (
      tenant_id text NOT NULL,
      id text NOT NULL CHECK (id ~ '^dbf_[a-z0-9][a-z0-9_]{0,63}$'),
      panel_id text NOT NULL,
      decision text NOT NULL CHECK (decision IN ('hire', 'no_hire')),
      reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000),
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      recorded_at timestamptz NOT NULL,
      supersedes_id text CHECK (supersedes_id <> id),
      PRIMARY KEY (tenant_id, id),
      UNIQUE (tenant_id, panel_id, id),
      UNIQUE (tenant_id, supersedes_id),
      FOREIGN KEY (tenant_id, panel_id) REFERENCES scorecard_panels (tenant_id, id),
      FOREIGN KEY (tenant_id, panel_id, supersedes_id)
        REFERENCES scorecard_debriefs (tenant_id, panel_id, id)
    );
    CREATE UNIQUE INDEX scorecard_debriefs_one_first
      ON scorecard_debriefs (tenant_id, panel_id) WHERE supersedes_id IS NULL
  """)

  # A Reviewer may not read another assignment's rows, yet their transaction must know whether
  # the Panel is revealed and which Panel their grant is for. These definer functions answer
  # that, owned by a role that reads only the ids and times they need.
  op.execute(f"""
    GRANT USAGE ON SCHEMA app, public TO {PANEL_ROLE};
    GRANT SELECT (tenant_id, id, closed_at) ON scorecard_panels TO {PANEL_ROLE};
    GRANT SELECT (tenant_id, id, panel_id) ON scorecard_assignments TO {PANEL_ROLE};
    GRANT SELECT (tenant_id, assignment_id, submitted_at) ON scorecard_submissions TO {PANEL_ROLE};
    CREATE POLICY panel_reader ON scorecard_panels FOR SELECT TO {PANEL_ROLE}
      USING (tenant_id = app.tenant_id());
    CREATE POLICY panel_reader ON scorecard_assignments FOR SELECT TO {PANEL_ROLE}
      USING (tenant_id = app.tenant_id());
    CREATE POLICY panel_reader ON scorecard_submissions FOR SELECT TO {PANEL_ROLE}
      USING (tenant_id = app.tenant_id());

    CREATE FUNCTION app.scorecard_assignment_panel() RETURNS text
      LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      BEGIN ATOMIC
        SELECT assignment.panel_id FROM public.scorecard_assignments AS assignment
        WHERE assignment.tenant_id = app.tenant_id() AND assignment.id = app.assignment_id();
      END;

    -- The Reveal, computed: when the Panel was closed, else when its last assignment submitted;
    -- NULL while any assignment has no Scorecard.
    CREATE FUNCTION app.scorecard_revealed_at(tenant text, panel text) RETURNS timestamptz
      LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      BEGIN ATOMIC
        SELECT coalesce(
          revealed.closed_at,
          CASE WHEN bool_and(submission.assignment_id IS NOT NULL)
            THEN max(submission.submitted_at) END
        )
        FROM public.scorecard_panels AS revealed
        LEFT JOIN public.scorecard_assignments AS assignment
          ON assignment.tenant_id = revealed.tenant_id AND assignment.panel_id = revealed.id
        LEFT JOIN public.scorecard_submissions AS submission
          ON submission.tenant_id = assignment.tenant_id
          AND submission.assignment_id = assignment.id
        WHERE revealed.tenant_id = scorecard_revealed_at.tenant
          AND revealed.id = scorecard_revealed_at.panel
        GROUP BY revealed.closed_at;
      END;

    -- How many Reviewers the Panel has, for the Reveal event the last Reviewer's submit emits.
    CREATE FUNCTION app.scorecard_assignment_count(tenant text, panel text) RETURNS integer
      LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      BEGIN ATOMIC
        SELECT count(*)::integer FROM public.scorecard_assignments AS assignment
        WHERE assignment.tenant_id = scorecard_assignment_count.tenant
          AND assignment.panel_id = scorecard_assignment_count.panel;
      END;

    REVOKE EXECUTE ON FUNCTION {", ".join(FUNCTIONS)} FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION {", ".join(FUNCTIONS)} TO talentflow_app;
    GRANT {PANEL_ROLE} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE;
    GRANT CREATE ON SCHEMA app TO {PANEL_ROLE};
    ALTER FUNCTION {FUNCTIONS[0]} OWNER TO {PANEL_ROLE};
    ALTER FUNCTION {FUNCTIONS[1]} OWNER TO {PANEL_ROLE};
    ALTER FUNCTION {FUNCTIONS[2]} OWNER TO {PANEL_ROLE};
    REVOKE CREATE ON SCHEMA app FROM {PANEL_ROLE};

    -- A Recruiter's reach into a Panel's rows. A Reviewer also sees their own Panel row, so
    -- the Clearance check keeps them out of the other assignments.
    CREATE FUNCTION app.scorecard_recruiter_panel(tenant text, panel text) RETURNS boolean
      LANGUAGE sql STABLE PARALLEL SAFE
      SET search_path = pg_catalog, pg_temp
      RETURN app.clearance() IS NOT NULL AND EXISTS (
        SELECT FROM public.scorecard_panels AS visible
        WHERE visible.tenant_id = tenant AND visible.id = panel
      )
  """)

  for table in (
    "scorecard_rubrics",
    "scorecard_panels",
    "scorecard_assignments",
    "scorecard_submissions",
    "scorecard_ratings",
    "scorecard_debriefs",
  ):
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

  # Rubrics are seeded; no editor writes them.
  op.execute("""
    CREATE POLICY recruiter_rubric ON scorecard_rubrics FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND app.clearance() IS NOT NULL);
    CREATE POLICY guest_rubric ON scorecard_rubrics FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND EXISTS (
        SELECT FROM scorecard_panels AS panel
        WHERE panel.tenant_id = scorecard_rubrics.tenant_id
          AND panel.id = app.scorecard_assignment_panel()
          AND panel.rubric_id = scorecard_rubrics.id
          AND panel.rubric_revision = scorecard_rubrics.revision
      ));
    GRANT SELECT ON scorecard_rubrics TO talentflow_app
  """)

  op.execute(f"""
    CREATE POLICY recruiter_panel ON scorecard_panels FOR SELECT TO talentflow_app
      USING ({RECRUITER});
    CREATE POLICY guest_panel ON scorecard_panels FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND id = app.scorecard_assignment_panel());
    CREATE POLICY new_panel ON scorecard_panels FOR INSERT TO talentflow_app
      WITH CHECK ({RECRUITER} AND closed_at IS NULL AND created_at = current_timestamp);
    CREATE POLICY close_panel ON scorecard_panels FOR UPDATE TO talentflow_app
      USING ({RECRUITER} AND app.scorecard_revealed_at(tenant_id, id) IS NULL)
      WITH CHECK ({RECRUITER} AND closed_at = current_timestamp);
    GRANT SELECT, INSERT ON scorecard_panels TO talentflow_app;
    GRANT UPDATE (closed_at) ON scorecard_panels TO talentflow_app
  """)

  # A Panel's assignments are fixed: only the transaction that created the Panel adds them, so
  # a revealed Panel can never gain an assignment and become unrevealed.
  op.execute(f"""
    CREATE POLICY recruiter_assignment ON scorecard_assignments FOR SELECT TO talentflow_app
      USING (app.scorecard_recruiter_panel(tenant_id, panel_id));
    CREATE POLICY guest_assignment ON scorecard_assignments FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND id = app.assignment_id());
    CREATE POLICY new_assignment ON scorecard_assignments FOR INSERT TO talentflow_app
      WITH CHECK (
        app.scorecard_recruiter_panel(tenant_id, panel_id)
        AND issued_at = current_timestamp
        AND EXISTS (
          SELECT FROM scorecard_panels AS panel
          WHERE panel.tenant_id = scorecard_assignments.tenant_id
            AND panel.id = scorecard_assignments.panel_id
            AND panel.created_at = current_timestamp
        )
      );
    GRANT SELECT, INSERT ON scorecard_assignments TO talentflow_app;

    CREATE POLICY recruiter_submission ON scorecard_submissions FOR SELECT TO talentflow_app
      USING (app.scorecard_recruiter_panel(tenant_id, panel_id));
    CREATE POLICY guest_submission ON scorecard_submissions FOR SELECT TO talentflow_app
      USING ({OWN_ASSIGNMENT});
    CREATE POLICY new_submission ON scorecard_submissions FOR INSERT TO talentflow_app
      WITH CHECK (
        {OWN_ASSIGNMENT}
        AND submitted_at = current_timestamp
        AND EXISTS (
          SELECT FROM scorecard_assignments AS assignment
          WHERE assignment.tenant_id = scorecard_submissions.tenant_id
            AND assignment.id = scorecard_submissions.assignment_id
            AND assignment.panel_id = scorecard_submissions.panel_id
            AND assignment.expires_at > current_timestamp
        )
        AND app.scorecard_revealed_at(tenant_id, panel_id) IS NULL
      );
    GRANT SELECT, INSERT ON scorecard_submissions TO talentflow_app;

    CREATE POLICY recruiter_rating ON scorecard_ratings FOR SELECT TO talentflow_app
      USING (
        app.scorecard_recruiter_panel(tenant_id, panel_id)
        AND app.scorecard_revealed_at(tenant_id, panel_id) IS NOT NULL
      );
    CREATE POLICY guest_rating ON scorecard_ratings FOR SELECT TO talentflow_app
      USING ({OWN_ASSIGNMENT});
    CREATE POLICY new_rating ON scorecard_ratings FOR INSERT TO talentflow_app
      WITH CHECK (
        {OWN_ASSIGNMENT}
        AND EXISTS (
          SELECT FROM scorecard_submissions AS submission
          JOIN scorecard_rubrics AS rubric
            ON rubric.tenant_id = submission.tenant_id
            AND rubric.id = submission.rubric_id
            AND rubric.revision = submission.rubric_revision
          WHERE submission.tenant_id = scorecard_ratings.tenant_id
            AND submission.assignment_id = scorecard_ratings.assignment_id
            AND submission.submitted_at = current_timestamp
            AND rubric.criteria @> jsonb_build_array(
              jsonb_build_object('key', scorecard_ratings.criterion_key)
            )
        )
      );
    GRANT SELECT, INSERT ON scorecard_ratings TO talentflow_app;

    CREATE POLICY recruiter_debrief ON scorecard_debriefs FOR SELECT TO talentflow_app
      USING (app.scorecard_recruiter_panel(tenant_id, panel_id));
    CREATE POLICY new_debrief ON scorecard_debriefs FOR INSERT TO talentflow_app
      WITH CHECK (
        app.scorecard_recruiter_panel(tenant_id, panel_id)
        AND recorded_at = current_timestamp
        AND app.scorecard_revealed_at(tenant_id, panel_id) IS NOT NULL
        AND EXISTS (
          SELECT FROM scorecard_panels AS panel
          WHERE panel.tenant_id = scorecard_debriefs.tenant_id
            AND panel.id = scorecard_debriefs.panel_id
            AND panel.owner_actor_id = scorecard_debriefs.actor_id
        )
      );
    GRANT SELECT, INSERT ON scorecard_debriefs TO talentflow_app
  """)


def downgrade() -> None:
  # Policies that call the panel role's functions go before the functions, and the functions
  # before the tables they read. The role stays because other databases may be using it.
  op.execute(f"""
    DROP TABLE scorecard_debriefs, scorecard_ratings;
    DROP FUNCTION app.scorecard_recruiter_panel(text, text) CASCADE;
    DROP POLICY guest_rubric ON scorecard_rubrics;
    DROP POLICY guest_panel ON scorecard_panels;
    DROP POLICY close_panel ON scorecard_panels;
    DROP POLICY new_submission ON scorecard_submissions;
    SET LOCAL ROLE {PANEL_ROLE};
    DROP FUNCTION {", ".join(FUNCTIONS)};
    RESET ROLE;
    DROP TABLE scorecard_submissions, scorecard_assignments, scorecard_panels, scorecard_rubrics;
    DROP FUNCTION app.assignment_id();
    REVOKE USAGE ON SCHEMA app, public FROM {PANEL_ROLE}
  """)
