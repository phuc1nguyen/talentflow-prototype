"""Install the completed synthetic Carbon Bank interview for the Stage 07 demo."""

from datetime import UTC, datetime

import psycopg
from psycopg.types.json import Jsonb

TENANT = "ten_carbon_bank"
PANEL = "pan_3c6vz8k2"
REQUISITION = "req_7w3vk2r9"
CANDIDATE = "cand_6j8pz5m4"
INTERVIEW = "int_2k9qm4v7"
RUBRIC = "rub_7c4zk9q2"
REVISION = 1
DEBRIEF_ACTOR = "act_5r8kn2w7"
ASSIGNED = ("act_3r8xn2q6", "act_8j3kv5t1")
CRITERIA = [
  {
    "key": "evidence",
    "label": "Explains supporting evidence",
    "anchors": {
      "1": "No concrete example",
      "3": "One concrete example",
      "5": "Example and corroborating check",
    },
  },
  {
    "key": "risk",
    "label": "Explains an operational risk",
    "anchors": {
      "1": "No risk named",
      "3": "Risk and mitigation",
      "5": "Risk, mitigation and follow-up check",
    },
  },
]
DOSSIER = "The interview covered how Candidate A verifies a control and addresses operational risk."


def install_stage07(owner_url: str) -> None:
  identity = (TENANT, PANEL)
  panel_data = (
    REQUISITION,
    CANDIDATE,
    INTERVIEW,
    datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
    "Candidate A",
    DOSSIER,
    RUBRIC,
    REVISION,
  )
  panel_policy = (2, DEBRIEF_ACTOR, len(ASSIGNED))
  with psycopg.connect(owner_url) as connection:
    # The selected synthetic profile's owner seeds these static rows. The table locks keep
    # the temporary exemption invisible to concurrent transactions, including if seeding fails.
    connection.execute("ALTER TABLE scorecard_panels NO FORCE ROW LEVEL SECURITY")
    connection.execute("ALTER TABLE scorecard_assignments NO FORCE ROW LEVEL SECURITY")
    created = connection.execute(
      """
      INSERT INTO scorecard_panels (
        tenant_id, id, requisition_id, candidate_id, interview_id, completed_at,
        candidate_label, dossier, rubric_id, rubric_revision, criteria, tier, debrief_actor_id,
        required_count
      ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
      ON CONFLICT (tenant_id, id) DO NOTHING RETURNING id
      """,
      (*identity, *panel_data, Jsonb(CRITERIA), *panel_policy),
    ).fetchone()
    if created is not None:
      connection.cursor().executemany(
        """
        INSERT INTO scorecard_assignments (
          tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id
        ) VALUES (%s, %s, %s, %s, %s, %s)
        """,
        [(*identity, CANDIDATE, RUBRIC, REVISION, actor) for actor in ASSIGNED],
      )
    saved = connection.execute(
      """
      SELECT requisition_id, candidate_id, interview_id, completed_at, candidate_label,
        dossier, rubric_id, rubric_revision, criteria, tier, debrief_actor_id, required_count
      FROM scorecard_panels WHERE (tenant_id, id) = (%s, %s)
      """,
      identity,
    ).fetchone()
    assignments = connection.execute(
      """
      SELECT actor_id FROM scorecard_assignments WHERE (tenant_id, panel_id) = (%s, %s)
      """,
      identity,
    ).fetchall()
    if saved != (*panel_data, CRITERIA, *panel_policy) or set(assignments) != {
      (actor,) for actor in ASSIGNED
    }:
      raise ValueError("The stored synthetic panel conflicts with the fixture")
    connection.execute("ALTER TABLE scorecard_assignments FORCE ROW LEVEL SECURITY")
    connection.execute("ALTER TABLE scorecard_panels FORCE ROW LEVEL SECURITY")
