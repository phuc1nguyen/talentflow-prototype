"""Synthetic in-memory data for the prototype, shaped like the screening and telemetry models."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from enum import StrEnum

from talentflow.core.screening.inference import band
from talentflow.core.screening.model import Band
from talentflow.core.screening.queue import JobState, TriageReason

ICT = timezone(timedelta(hours=7), "ICT")
NOW = datetime(2026, 12, 16, 7, 40, tzinfo=UTC)


class Role(StrEnum):
  recruiter = "recruiter"
  admin = "admin"


@dataclass(frozen=True)
class Tenant:
  key: str
  ref: str
  name: str


SILICO = Tenant("silico", "ten_silico", "Silico")
CARBON_BANK = Tenant("carbon_bank", "ten_carbon_bank", "Carbon Bank")
TENANTS = (CARBON_BANK, SILICO)


@dataclass(frozen=True)
class Pod:
  id: str
  tenant: Tenant
  name: str


LANTERN = Pod("pod_7p2m", SILICO, "Lantern Pod")
MERIDIAN = Pod("pod_8v6n", SILICO, "Meridian Pod")
PODS = (LANTERN, MERIDIAN)


@dataclass(frozen=True)
class Account:
  id: str
  name: str
  role: Role
  tenant: Tenant
  pod: Pod | None
  clearance: int | None
  demonstrates: str

  @property
  def is_admin(self) -> bool:
    return self.role is Role.admin


ACCOUNT_LIST = (
  Account(
    "act_2c7hn5q8",
    "Trần Mai Anh",
    Role.recruiter,
    SILICO,
    LANTERN,
    2,
    "Silico's cobalt theme and roomy density; sees only Lantern Pod's Screening Jobs.",
  ),
  Account(
    "act_9k2mz7r6",
    "Lê Hoàng Nam",
    Role.recruiter,
    SILICO,
    MERIDIAN,
    2,
    "Pod isolation: same Tenant, but none of Lantern Pod's Candidates appear.",
  ),
  Account(
    "act_4d7yr5v2",
    "Phạm Thu Trang",
    Role.recruiter,
    CARBON_BANK,
    None,
    3,
    "Carbon Bank's compact teal theme; Clearance 3 shows the executive-band Candidates.",
  ),
  Account(
    "act_5y4js6t8",
    "Vũ Đức Minh",
    Role.recruiter,
    CARBON_BANK,
    None,
    2,
    "Clearance 2: the same queue with every Clearance 3 Candidate hidden.",
  ),
  Account(
    "act_8s3vn6q1",
    "Đoàn Hữu Tín",
    Role.admin,
    SILICO,
    None,
    None,
    "Admin for Silico only: telemetry, Requisitions, Client Pods and the screening queue.",
  ),
  Account(
    "act_2w7kd4m9",
    "Mạc Thị Lan",
    Role.admin,
    CARBON_BANK,
    None,
    None,
    "Admin for Carbon Bank only: same console, scoped to the other Tenant.",
  ),
)
ACCOUNTS = {account.id: account for account in ACCOUNT_LIST}


@dataclass(frozen=True)
class Criterion:
  key: str
  points: int
  label: str


@dataclass(frozen=True)
class Requisition:
  id: str
  tenant: Tenant
  pod: Pod | None
  title: str
  policy_version: str
  criteria: tuple[Criterion, ...]

  def label(self, key: str) -> str:
    return next(c.label for c in self.criteria if c.key == key)


CASE_SYSTEMS = Requisition(
  "req_2c7hn5q8",
  SILICO,
  LANTERN,
  "Case systems specialist",
  "case-systems-v3",
  (
    Criterion("python_services", 30, "Python service design"),
    Criterion("postgres", 25, "PostgreSQL schema and query tuning"),
    Criterion("queue", 25, "Async job queue operations"),
    Criterion("on_call", 20, "On-call incident handling"),
  ),
)
DATA_QUALITY = Requisition(
  "req_3p7mx6d9",
  SILICO,
  LANTERN,
  "Data quality specialist",
  "data-quality-v1",
  (
    Criterion("data_contracts", 35, "Data contracts between teams"),
    Criterion("sql", 35, "SQL for validation queries"),
    Criterion("testing", 30, "Automated data tests"),
  ),
)
OPERATIONS = Requisition(
  "req_9k2mz7r6",
  SILICO,
  MERIDIAN,
  "Operations analyst",
  "operations-v2",
  (
    Criterion("sql", 30, "SQL reporting"),
    Criterion("reporting", 30, "Operational dashboards"),
    Criterion("process", 40, "Process improvement"),
  ),
)
RECONCILIATION = Requisition(
  "req_4d7yr5v2",
  CARBON_BANK,
  None,
  "Reconciliation analyst",
  "bp02-criteria-v1",
  (
    Criterion("sql", 25, "SQL joins for case reconciliation"),
    Criterion("queue", 35, "Hàng đợi bất đồng bộ / async job queue"),
    Criterion("audit", 25, "Đối soát nhật ký / audit trail reconciliation"),
    Criterion("continuity", 15, "Disaster-recovery rehearsal"),
  ),
)
TREASURY = Requisition(
  "req_7w3vk2r9",
  CARBON_BANK,
  None,
  "Treasury systems lead",
  "treasury-lead-v1",
  (
    Criterion("core_banking", 40, "Core banking platform ownership"),
    Criterion("audit", 30, "Regulatory audit preparation"),
    Criterion("leadership", 30, "Leading an engineering team"),
  ),
)
REQUISITIONS = (CASE_SYSTEMS, DATA_QUALITY, OPERATIONS, RECONCILIATION, TREASURY)


@dataclass(frozen=True)
class Evidence:
  criterion: str
  page: int
  quote: str


@dataclass(frozen=True)
class Evaluation:
  policy_version: str
  score: float
  band: Band
  matched: tuple[Evidence, ...]
  missing: tuple[str, ...]
  model: str


@dataclass(frozen=True)
class Disposition:
  revision: int
  decision: str
  rationale: str
  actor: Account
  recorded_at: datetime


@dataclass(frozen=True)
class Segment:
  text: str
  criterion: str | None


@dataclass(frozen=True)
class Job:
  id: str
  requisition: Requisition
  candidate_id: str
  candidate_name: str
  tier: int
  state: JobState
  attempt: int
  queued_at: datetime
  updated_at: datetime
  pages: tuple[str, ...] = ()
  evaluation: Evaluation | None = None
  triage_reason: TriageReason | None = None
  disposition: Disposition | None = None

  @property
  def tenant(self) -> Tenant:
    return self.requisition.tenant

  @property
  def pod(self) -> Pod | None:
    return self.requisition.pod

  @property
  def column(self) -> str:
    """Where the job sits on a board: its Band once evaluated, else its queue state."""
    if self.evaluation is not None:
      return self.evaluation.band.value
    return "triage" if self.state is JobState.triage else "in_progress"

  def marked_page(self, number: int) -> tuple[Segment, ...]:
    """The page's text split around each Evidence quote cited on it."""
    text = self.pages[number - 1]
    quotes = sorted(
      (
        (text.index(e.quote), e)
        for e in (self.evaluation.matched if self.evaluation else ())
        if e.page == number
      ),
      key=lambda pair: pair[0],
    )
    segments: list[Segment] = []
    cursor = 0
    for start, evidence in quotes:
      segments.append(Segment(text[cursor:start], None))
      segments.append(Segment(evidence.quote, evidence.criterion))
      cursor = start + len(evidence.quote)
    segments.append(Segment(text[cursor:], None))
    return tuple(segments)


MODEL = "screening-mock-2026-12"


def _at(minutes_ago: int) -> datetime:
  return NOW - timedelta(minutes=minutes_ago)


def _evaluated(
  job_id: str,
  requisition: Requisition,
  candidate: tuple[str, str, int],
  score: float,
  pages: tuple[str, ...],
  evidence: tuple[tuple[str, int, str], ...],
  minutes_ago: int,
  disposition: Disposition | None = None,
) -> Job:
  matched = tuple(Evidence(*item) for item in evidence)
  for item in matched:
    assert item.quote in pages[item.page - 1], (job_id, item.quote)
  cited = {item.criterion for item in matched}
  evaluation = Evaluation(
    requisition.policy_version,
    score,
    band(score),
    matched,
    tuple(c.key for c in requisition.criteria if c.key not in cited),
    MODEL,
  )
  return Job(
    job_id,
    requisition,
    candidate[0],
    candidate[1],
    candidate[2],
    JobState.completed,
    1,
    _at(minutes_ago + 6),
    _at(minutes_ago),
    pages,
    evaluation,
    disposition=disposition,
  )


def _pending(
  job_id: str,
  requisition: Requisition,
  candidate: tuple[str, str, int],
  state: JobState,
  minutes_ago: int,
  *,
  attempt: int = 0,
  reason: TriageReason | None = None,
) -> Job:
  return Job(
    job_id,
    requisition,
    candidate[0],
    candidate[1],
    candidate[2],
    state,
    attempt,
    _at(minutes_ago + 4),
    _at(minutes_ago),
    triage_reason=reason,
  )


JOBS = (
  _evaluated(
    "job_4m8q2v7k",
    CASE_SYSTEMS,
    ("cand_3k8vq2m7", "Đặng Thu Hà", 2),
    0.86,
    (
      "Đặng Thu Hà. Backend engineer, seven years on payment and case-management services.",
      "Designed Python services on FastAPI that route 40,000 case updates a day. Moved the case "
      "store to PostgreSQL with partitioned tables and tuned the slowest reports from 9 s to "
      "400 ms.",
      "Ran the async job queue for document imports: idempotent workers, retries with backoff "
      "and a morning review of dead letters.",
      "Education: B.Sc. Computer Science. Languages: Vietnamese, English.",
    ),
    (
      ("python_services", 2, "Designed Python services on FastAPI that route 40,000 case updates"),
      ("postgres", 2, "tuned the slowest reports from 9 s to 400 ms"),
      ("queue", 3, "idempotent workers, retries with backoff"),
    ),
    35,
    Disposition(
      1,
      "shortlist",
      "Evidence covers three of four criteria; ask about on-call in the first call.",
      ACCOUNTS["act_2c7hn5q8"],
      _at(20),
    ),
  ),
  _evaluated(
    "job_7r3k9w2p",
    CASE_SYSTEMS,
    ("cand_7m2xk9d4", "Phan Minh Khôi", 2),
    0.68,
    (
      "Phan Minh Khôi. Software engineer, four years in logistics.",
      "Built Python services for shipment tracking and owned the retry queue that feeds partner "
      "carriers.",
      "Volunteer mentor at a local coding club.",
    ),
    (
      ("python_services", 2, "Built Python services for shipment tracking"),
      ("queue", 2, "owned the retry queue that feeds partner carriers"),
    ),
    52,
  ),
  _evaluated(
    "job_2x6n4d8s",
    DATA_QUALITY,
    ("cand_9d4wz6k1", "Lý Bảo Ngọc", 1),
    0.41,
    (
      "Lý Bảo Ngọc. Analyst, three years in retail reporting.",
      "Wrote SQL checks that compare daily sales extracts against the ledger before publishing.",
    ),
    (("sql", 2, "Wrote SQL checks that compare daily sales extracts against the ledger"),),
    74,
  ),
  _evaluated(
    "job_9c5v1m3t",
    CASE_SYSTEMS,
    ("cand_2p7kc5x9", "Hồ Gia Bảo", 1),
    0.22,
    (
      "Hồ Gia Bảo. IT support technician, two years.",
      "Joined the weekend on-call rotation for the office network.",
    ),
    (("on_call", 2, "Joined the weekend on-call rotation"),),
    96,
  ),
  _pending(
    "job_3h7p5q1z", CASE_SYSTEMS, ("cand_5w1nr8t3", "Trịnh Quốc Anh", 2), JobState.queued, 3
  ),
  _pending(
    "job_8w2j6k4r",
    DATA_QUALITY,
    ("cand_8c3jm6v2", "Châu Ngọc Diệp", 2),
    JobState.running,
    1,
    attempt=1,
  ),
  _pending(
    "job_5t9b3n7x",
    CASE_SYSTEMS,
    ("cand_4h9tq1z7", "Mai Văn Lộc", 2),
    JobState.triage,
    41,
    attempt=1,
    reason=TriageReason.model_evidence_not_on_page,
  ),
  _evaluated(
    "job_6f2r8m1v",
    OPERATIONS,
    ("cand_6v2kp9w4", "Võ Khánh Linh", 2),
    0.81,
    (
      "Võ Khánh Linh. Operations analyst, six years in fulfilment centers.",
      "Rebuilt the weekly SQL reporting for twelve warehouses. Published operational dashboards "
      "the floor leads check every shift.",
      "Cut pick-to-pack time by 18% through a process improvement program with the floor teams.",
    ),
    (
      ("sql", 2, "Rebuilt the weekly SQL reporting for twelve warehouses"),
      ("reporting", 2, "Published operational dashboards"),
      ("process", 3, "Cut pick-to-pack time by 18% through a process improvement program"),
    ),
    28,
  ),
  _evaluated(
    "job_1d4s7k9q",
    OPERATIONS,
    ("cand_1x8mt4c6", "Bùi Thanh Tâm", 2),
    0.57,
    (
      "Bùi Thanh Tâm. Shift supervisor, five years.",
      "Ran a process improvement pilot that reduced returns handling time.",
    ),
    (("process", 2, "Ran a process improvement pilot"),),
    63,
  ),
  _pending(
    "job_4p8z2c6w",
    OPERATIONS,
    ("cand_3q6zr2n8", "Hà Thị Mơ", 2),
    JobState.triage,
    88,
    attempt=3,
    reason=TriageReason.attempts_exhausted,
  ),
  _pending("job_7k1x5r3n", OPERATIONS, ("cand_7t4kd1m5", "Quách Văn Sơn", 1), JobState.queued, 2),
  _evaluated(
    "job_2b9m4t6y",
    RECONCILIATION,
    ("cand_5b3nq7x2", "Ngô Hải Yến", 2),
    0.88,
    (
      "Ngô Hải Yến. Reconciliation engineer, eight years in retail banking.",
      "Wrote SQL joins for case reconciliation across card and ledger systems. Ran an async job "
      "queue that settles 2 million entries overnight.",
      "Led audit trail reconciliation for two external audits.",
      "Certifications: none listed.",
    ),
    (
      ("sql", 2, "Wrote SQL joins for case reconciliation"),
      ("queue", 2, "Ran an async job queue that settles 2 million entries overnight"),
      ("audit", 3, "Led audit trail reconciliation for two external audits"),
    ),
    31,
  ),
  _evaluated(
    "job_8n3q7v1c",
    TREASURY,
    ("cand_6j8pz5m4", "Đỗ Quang Huy", 3),
    0.83,
    (
      "Đỗ Quang Huy. Engineering manager, twelve years.",
      "Owned the core banking platform upgrade for a regional bank.",
      "Prepared three regulatory audits. Leads a team of fourteen engineers.",
    ),
    (
      ("core_banking", 2, "Owned the core banking platform upgrade"),
      ("audit", 3, "Prepared three regulatory audits"),
      ("leadership", 3, "Leads a team of fourteen engineers"),
    ),
    47,
  ),
  _evaluated(
    "job_5j6w2p8d",
    RECONCILIATION,
    ("cand_2r5wm8k3", "Tạ Minh Châu", 2),
    0.72,
    (
      "Tạ Minh Châu. Data engineer, five years.",
      "Wrote SQL joins for case reconciliation in a payments team.",
      "Rehearsed disaster recovery twice a year for the settlement database.",
    ),
    (
      ("sql", 2, "Wrote SQL joins for case reconciliation"),
      ("continuity", 3, "Rehearsed disaster recovery twice a year"),
    ),
    58,
  ),
  _evaluated(
    "job_3v7c9h2k",
    TREASURY,
    ("cand_8k1vx3p6", "Lâm Đức Thịnh", 3),
    0.35,
    (
      "Lâm Đức Thịnh. Treasury analyst, nine years.",
      "Supported the core banking platform cut-over as the treasury business contact.",
    ),
    (("core_banking", 2, "Supported the core banking platform cut-over"),),
    69,
  ),
  _evaluated(
    "job_9q4r6b1m",
    RECONCILIATION,
    ("cand_4m7tz2q9", "Kiều Phương Thảo", 1),
    0.18,
    (
      "Kiều Phương Thảo. Customer service lead, three years.",
      "Handled audit requests from branch managers.",
    ),
    (("audit", 2, "Handled audit requests"),),
    110,
  ),
  _pending(
    "job_6m1t8x4f",
    RECONCILIATION,
    ("cand_9p2kc6w1", "Đinh Gia Hân", 2),
    JobState.running,
    1,
    attempt=2,
  ),
  _pending(
    "job_1y5k3z7h",
    RECONCILIATION,
    ("cand_3n8vq5t2", "Lưu Thế Vinh", 2),
    JobState.triage,
    77,
    attempt=1,
    reason=TriageReason.unreadable_pdf,
  ),
  _pending("job_4c8w1n5j", TREASURY, ("cand_7z3mk1r4", "Tô Bảo Khang", 3), JobState.queued, 4),
)
JOB_BY_ID = {job.id: job for job in JOBS}


def visible_jobs(account: Account) -> tuple[Job, ...]:
  """A Recruiter sees their Tenant's jobs in their Client Pod up to their Clearance; an Admin sees
  every job in their Tenant."""
  return tuple(
    job
    for job in JOBS
    if job.tenant == account.tenant
    and (
      account.is_admin
      or ((account.pod is None or job.pod == account.pod) and job.tier <= (account.clearance or 0))
    )
  )


def visible_job(account: Account, job_id: str) -> Job | None:
  job = JOB_BY_ID.get(job_id)
  return job if job is not None and job in visible_jobs(account) else None


@dataclass(frozen=True)
class Event:
  """A usage event as the telemetry guide shapes it; properties hold numbers, enums and refs."""

  event_id: str
  event_name: str
  ui_trigger: str | None
  tenant: Tenant
  pod: Pod | None
  properties: tuple[tuple[str, str], ...]
  occurred_at: datetime


def _events() -> tuple[Event, ...]:
  events: list[Event] = []
  for job in JOBS:
    refs = (
      ("job", job.id),
      ("candidate", job.candidate_id),
      ("requisition", job.requisition.id),
    )
    events.append(
      Event(
        f"evt_{job.id[4:]}q",
        "screening.job_queued",
        "upload_cv",
        job.tenant,
        job.pod,
        refs,
        job.queued_at,
      )
    )
    if job.evaluation is not None:
      evaluation = job.evaluation
      events.append(
        Event(
          f"evt_{job.id[4:]}s",
          "screening.evaluation_scored",
          None,
          job.tenant,
          job.pod,
          (
            *refs,
            ("band", evaluation.band.value),
            ("score", f"{evaluation.score:.2f}"),
            ("matched_criteria", str(len(evaluation.matched))),
            ("missing_criteria", str(len(evaluation.missing))),
            ("page_count", str(len(job.pages))),
            ("latency_ms", str(900 + len(job.pages) * 310)),
          ),
          job.updated_at,
        )
      )
    if job.triage_reason is not None:
      events.append(
        Event(
          f"evt_{job.id[4:]}t",
          "screening.job_triaged",
          None,
          job.tenant,
          job.pod,
          (*refs, ("reason", job.triage_reason.value)),
          job.updated_at,
        )
      )
    if job.disposition is not None:
      events.append(
        Event(
          f"evt_{job.id[4:]}d",
          "screening.disposition_saved",
          "save_disposition",
          job.tenant,
          job.pod,
          (
            ("job", job.id),
            ("actor", job.disposition.actor.id),
            ("decision", job.disposition.decision),
          ),
          job.disposition.recorded_at,
        )
      )
  return tuple(sorted(events, key=lambda event: event.occurred_at, reverse=True))


EVENTS = _events()


def events_for(tenant: Tenant) -> tuple[Event, ...]:
  return tuple(event for event in EVENTS if event.tenant == tenant)


def ict(moment: datetime) -> str:
  return moment.astimezone(ICT).strftime("%d %b %Y, %H:%M ICT")


def ago(moment: datetime) -> str:
  minutes = int((NOW - moment).total_seconds() // 60)
  return "just now" if minutes < 1 else f"{minutes} min ago"
