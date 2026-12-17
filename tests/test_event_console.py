"""The live event console reads `TELEMETRY_PATH` back for one Tenant and its Client Pods."""

import json
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path

from fastapi import Request
from fastapi.testclient import TestClient
from support import ACTORS, REFERENCE_POD

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import admin, signed_in_recruiter
from talentflow.adapters.http.telemetry import configure_telemetry
from talentflow.adapters.telemetry.console import figures, scoped_events, scorecard_figures
from talentflow.adapters.telemetry.json_lines import JsonLinesSink
from talentflow.core.identity import Admin, Recruiter
from talentflow.core.telemetry import Ref, TelemetryEvent, TenantContext
from talentflow.core.tenancy import ActorId, AdminScope, TenantId

START = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
SILICO_POD = TenantContext(Ref("ten_silico"), REFERENCE_POD.ref)
SI_RECRUITER = ACTORS["SI_RECRUITER"]


def _event(
  name: str,
  context: TenantContext,
  seconds: float,
  tier: int | None = 1,
  **properties: float | Ref,
) -> str:
  if tier is not None:
    properties["confidentiality_tier"] = tier
  event = TelemetryEvent(name, context, properties, occurred_at=START + timedelta(seconds=seconds))
  stream = StringIO()
  JsonLinesSink(stream).emit(event)
  return stream.getvalue()


def _write(path: Path, *lines: str) -> Path:
  path.write_text("".join(lines), encoding="utf-8")
  return path


def _browser(path: Path) -> TestClient:
  app = create_app()
  configure_telemetry(app, path)
  recruiter = Recruiter(SI_RECRUITER.actor_id, SI_RECRUITER.scope)

  def signed_in(request: Request) -> Recruiter:
    request.state.recruiter = recruiter
    return recruiter

  app.dependency_overrides[signed_in_recruiter] = signed_in
  return TestClient(app)


def test_a_file_with_two_tenants_shows_only_the_signed_in_scope_newest_first(
  tmp_path: Path,
) -> None:
  job = Ref("job_first")
  path = _write(
    tmp_path / "telemetry.jsonl",
    _event("screening.job_queued", SILICO_POD, 0, job=job),
    _event("screening.job_queued", TenantContext(Ref("ten_carbon_bank")), 1, job=Ref("job_cb")),
    _event("screening.job_queued", TenantContext(Ref("ten_silico"), Ref("pod_8v6n")), 2),
    "not json\n",
    json.dumps(
      {
        "event_name": "x.y",
        "tenant_context": {"tenant": "ten_silico", "pod": []},
        "properties": {},
        "ui_trigger": None,
        "occurred_at": START.isoformat(),
      }
    )
    + "\n",
    json.dumps(
      {
        "event_name": "x.naive",
        "tenant_context": {"tenant": "ten_silico", "pod": None},
        "properties": {},
        "ui_trigger": None,
        "occurred_at": "2026-12-16T09:00:00",
      }
    )
    + "\n",
    json.dumps({"event_name": "<script>alert(1)</script>"}) + "\n",
    _event("screening.evaluation_scored", SILICO_POD, 3, job=job, latency_ms=120.0),
    _event("screening.disposition_saved", SILICO_POD, 4, job=job),
    _event("screening.job_queued", SILICO_POD, 5, tier=3, job=Ref("job_above_clearance")),
    _event("screening.approval_refused", TenantContext(Ref("ten_silico")), 6, tier=None, job=job),
  )

  page = _browser(path).get("/telemetry/")

  assert page.status_code == 200
  assert "job_cb" not in page.text and "pod_8v6n" not in page.text
  assert "job_above_clearance" not in page.text, "a tier 3 job is above clearance 2"
  assert "screening.approval_refused" not in page.text, "an event with no tier is hidden"
  assert "<script>alert" not in page.text and "x.naive" not in page.text
  shown = [
    page.text.index(f"<code>{name}</code>")
    for name in (
      "screening.disposition_saved",
      "screening.evaluation_scored",
      "screening.job_queued",
    )
  ]
  assert shown == sorted(shown)
  assert 'hx-trigger="every 3s"' in page.text
  live = _browser(path).get("/telemetry/live")
  assert live.status_code == 200 and "recruiter.html" not in live.text
  assert 'id="event-console"' in live.text and "rail-nav" not in live.text


def test_a_signed_out_visitor_sees_no_events(tmp_path: Path) -> None:
  path = _write(tmp_path / "telemetry.jsonl", _event("screening.job_queued", SILICO_POD, 0))
  app = create_app()
  configure_telemetry(app, path)

  page = TestClient(app).get("/telemetry/")

  assert page.status_code == 200
  assert "screening.job_queued" not in page.text


def test_the_figures_follow_the_19_formulas(tmp_path: Path) -> None:
  first, second = Ref("job_first"), Ref("job_second")
  model = {"page_count": 2, "text_page_count": 1}
  path = _write(
    tmp_path / "telemetry.jsonl",
    _event("screening.job_queued", SILICO_POD, 0, job=first),
    _event("screening.job_queued", SILICO_POD, 0, job=second),
    _event(
      "screening.evaluation_scored",
      SILICO_POD,
      10,
      job=first,
      latency_ms=200.0,
      token_cost_usd=0.02,
      **model,
    ),
    _event(
      "screening.inference_unavailable",
      SILICO_POD,
      12,
      job=second,
      latency_ms=400.0,
      token_cost_usd=0.0,
      **model,
    ),
    _event("screening.job_triaged", SILICO_POD, 12, job=second),
    _event("screening.job_triaged", SILICO_POD, 13, job=Ref("job_queued_before_the_tail")),
    _event("screening.disposition_saved", SILICO_POD, 40, job=first),
  )

  shown = {
    figure.label: figure.value for figure in figures(scoped_events(path, SI_RECRUITER.scope))
  }

  assert shown == {
    "Time to screen a CV, p50 / p95": "10.0 s / 10.0 s",
    "Model latency, p50 / p95": "200 ms / 400 ms",
    "Reviewer step time, p50": "30.0 s",
    "Manual triage rate": "50%",
    "AI cost per Evaluation": "$0.0200",
    "Share of pages parsed, readable CVs": "50%",
  }


def test_the_07_figures_follow_the_19_formulas_within_clearance(tmp_path: Path) -> None:
  revealed = "scorecards.panel_revealed"
  path = _write(
    tmp_path / "telemetry.jsonl",
    _event(revealed, SILICO_POD, 60, duration_sec=60.0, submitted_count=2, did_not_submit_count=0),
    _event(revealed, SILICO_POD, 90, duration_sec=300.0, submitted_count=1, did_not_submit_count=1),
    _event(revealed, SILICO_POD, 95, tier=3, duration_sec=9.0, did_not_submit_count=4),
  )

  shown = {
    figure.label: figure.value
    for figure in scorecard_figures(scoped_events(path, SI_RECRUITER.scope))
  }

  assert shown == {
    "Feedback wait per Candidate, p50 / p95": "60 s / 300 s",
    "Scorecards submitted before the Reveal": "75%",
  }
  assert "07 Blind Scorecards figures" in _browser(path).get("/telemetry/").text


def test_an_empty_or_missing_file_shows_no_data(tmp_path: Path) -> None:
  rows = scoped_events(tmp_path / "missing.jsonl", SI_RECRUITER.scope)

  assert rows == []
  assert {figure.value for figure in (*figures(rows), *scorecard_figures(rows))} == {"No data"}


def _admin_browser(path: Path, tenant: str) -> TestClient:
  app = create_app()
  configure_telemetry(app, path)
  signed_in = Admin(ActorId("act_8s3vn6q1"), AdminScope(TenantId(tenant)))

  def as_admin(request: Request) -> Admin:
    request.state.admin = signed_in
    return signed_in

  app.dependency_overrides[admin] = as_admin
  return TestClient(app)


def test_an_admin_sees_every_pod_and_tier_of_its_tenant_and_nothing_of_the_other(
  tmp_path: Path,
) -> None:
  path = _write(
    tmp_path / "telemetry.jsonl",
    _event("screening.job_queued", SILICO_POD, 0, job=Ref("job_reference_pod")),
    _event("screening.job_queued", TenantContext(Ref("ten_silico"), Ref("pod_8v6n")), 1, tier=3),
    _event("tenancy.ai_scoring_switched", TenantContext(Ref("ten_silico")), 2, tier=None),
    _event("screening.job_queued", TenantContext(Ref("ten_carbon_bank")), 3, job=Ref("job_cb")),
  )

  silico = _admin_browser(path, "ten_silico").get("/admin/telemetry/")
  live = _admin_browser(path, "ten_silico").get("/admin/telemetry/live")
  carbon_bank = _admin_browser(path, "ten_carbon_bank").get("/admin/telemetry/").text

  assert silico.status_code == live.status_code == 200
  assert all(
    text in silico.text
    for text in ("job_reference_pod", "pod_8v6n", "confidentiality_tier <code>3</code>")
  )
  assert "tenancy.ai_scoring_switched" in silico.text and "job_cb" not in silico.text
  assert 'hx-get="/admin/telemetry/live"' in silico.text and "rail-nav" not in live.text
  assert "job_cb" in carbon_bank and "job_reference_pod" not in carbon_bank
  assert [row.pod for row in scoped_events(path, AdminScope(TenantId("ten_silico")))] == [
    None,
    "pod_8v6n",
    REFERENCE_POD.value,
  ]
