"""Synthetic in-memory data for the prototype, shaped like the screening and telemetry models."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from enum import StrEnum
from hashlib import sha1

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
    "Lê Hoàng Phong",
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
PLATFORM = Requisition(
  "req_6t2wq8n4",
  SILICO,
  LANTERN,
  "Principal case-management platform engineer, document intake and asynchronous queue "
  "operations (remote-first, Đà Nẵng)",
  "case-platform-v1",
  (
    Criterion("python_services", 30, "Python service design"),
    Criterion("queue", 30, "Async job queue operations"),
    Criterion("on_call", 20, "On-call incident handling"),
    Criterion("mentoring", 20, "Mentoring engineers across Client Pods"),
  ),
)
SETTLEMENT = Requisition(
  "req_5m9xk3c7",
  CARBON_BANK,
  None,
  "Senior reconciliation and settlement platform engineer for cross-border card schemes "
  "(Hà Nội and Hồ Chí Minh City)",
  "settlement-v2",
  (
    Criterion("sql", 25, "SQL joins for case reconciliation"),
    Criterion("queue", 25, "Hàng đợi bất đồng bộ / async job queue"),
    Criterion("audit", 25, "Đối soát nhật ký / audit trail reconciliation"),
    Criterion("schemes", 25, "Card scheme settlement files"),
  ),
)
REQUISITIONS = (
  CASE_SYSTEMS,
  DATA_QUALITY,
  OPERATIONS,
  PLATFORM,
  RECONCILIATION,
  TREASURY,
  SETTLEMENT,
)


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
  anchor: int | None = None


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
        (text.index(e.quote), index, e)
        for index, e in enumerate(self.evaluation.matched if self.evaluation else (), 1)
        if e.page == number
      ),
      key=lambda triple: triple[0],
    )
    segments: list[Segment] = []
    cursor = 0
    for start, index, evidence in quotes:
      segments.append(Segment(text[cursor:start], None))
      segments.append(Segment(evidence.quote, evidence.criterion, index))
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


_SEEDED = (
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
      "Võ Khánh Linh. Operations analyst, six years in fulfillment centers.",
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
# Enough extra synthetic jobs that every list scrolls, with the longest names and quotes the
# layout has to wrap: compound Vietnamese names and multi-clause Evidence.
FAMILY = ("Nguyễn", "Trần", "Lê", "Phạm", "Huỳnh", "Võ", "Đặng", "Bùi", "Dương", "Lương")
GIVEN = (
  "Thị Thanh Xuân Quỳnh Như",
  "Hoàng Bảo Ngọc",
  "Phước Bửu Long Hoàng Minh Khang",
  "Minh Tuấn",
  "Nữ Diệu Huyền Trâm Anh",
  "Quang Vinh",
  "Thị Mỹ Duyên",
  "Đức Trọng",
)
PHRASES = {
  "python_services": "Designed Python services that split one monolith into four deployable units",
  "postgres": "tuned PostgreSQL indexes for the nightly case export",
  "queue": "kept the asynchronous job queue for document imports under five minutes of backlog "
  "through quarter-end peaks, with idempotent retries and a dead-letter review every morning",
  "on_call": "led the weekend on-call rotation and wrote the incident runbooks",
  "mentoring": "mentored six engineers across two Client Pods",
  "sql": "wrote SQL joins for case reconciliation between the card ledger and the settlement files",
  "audit": "prepared audit trail reconciliation packs for the external auditors",
  "continuity": "rehearsed disaster recovery for the settlement database twice a year",
  "schemes": "parsed card scheme settlement files from three networks",
  "core_banking": "owned the core banking platform interface for treasury",
  "leadership": "leads a team of nine engineers",
  "data_contracts": "agreed data contracts between the billing and support teams",
  "testing": "added automated data tests to every nightly load",
}


def _bulk(tenant: Tenant, requisitions: tuple[Requisition, ...], count: int) -> tuple[Job, ...]:
  jobs: list[Job] = []
  for i in range(count):
    key = sha1(f"{tenant.key}-{i}".encode()).hexdigest()
    requisition = requisitions[i % len(requisitions)]
    name = f"{FAMILY[i % len(FAMILY)]} {GIVEN[(i * 3) % len(GIVEN)]}"
    candidate = (
      f"cand_{key[8:16]}",
      name,
      1 + (i % 2) + (1 if tenant == CARBON_BANK and i % 5 == 0 else 0),
    )
    minutes = 120 + i * 17
    if i % 9 == 4:
      jobs.append(_pending(f"job_{key[:8]}", requisition, candidate, JobState.queued, minutes))
      continue
    cited = requisition.criteria[: 1 + i % len(requisition.criteria)]
    lines = [f"{name}. Engineer, {3 + i % 9} years."]
    lines += [f"{PHRASES[c.key][0].upper()}{PHRASES[c.key][1:]}." for c in cited]
    score = round(0.12 + 0.8 * len(cited) / len(requisition.criteria) - 0.03 * (i % 3), 2)
    jobs.append(
      _evaluated(
        f"job_{key[:8]}",
        requisition,
        candidate,
        score,
        (lines[0], " ".join(lines[1:])),
        tuple((c.key, 2, PHRASES[c.key][1:]) for c in cited),
        minutes,
      )
    )
  return tuple(jobs)


JOBS = (
  _SEEDED
  + _bulk(SILICO, (CASE_SYSTEMS, PLATFORM, DATA_QUALITY), 26)
  + _bulk(CARBON_BANK, (RECONCILIATION, SETTLEMENT, TREASURY), 26)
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
  if minutes < 1:
    return "just now"
  return f"{minutes} min ago" if minutes < 120 else f"{minutes // 60} h ago"


@dataclass(frozen=True)
class SampleCv:
  """A synthetic fixture PDF a demo user can screen instead of uploading a file.

  `expected` is what the deterministic mock scores it under the bp02 criteria, as the replay and
  handoff tests assert; None means no Evaluation is saved and the job goes to manual triage.
  """

  file: str
  label: str
  note: str
  pages: int
  expected: float | None
  triage: TriageReason | None = None

  @property
  def band(self) -> Band | None:
    return None if self.expected is None else band(self.expected)


SAMPLES = (
  SampleCv(
    "fixture-s04-si-high-cv.pdf",
    "Bilingual reconciliation CV, complete",
    "Evidence on pages 1 to 3; only disaster-recovery rehearsal is missing.",
    4,
    0.85,
  ),
  SampleCv(
    "fixture-s04-si-changed-cv.pdf",
    "Same CV, queue line moved to page 4",
    "Still Partial because every page is read; a 4,096-character cut would give 0.25.",
    4,
    0.60,
  ),
  SampleCv(
    "fixture-s04-si-mid-cv.pdf",
    "Same CV, audit line replaced",
    "Audit trail and disaster recovery are missing.",
    4,
    0.60,
  ),
  SampleCv(
    "fixture-s04-si-low-cv.pdf",
    "Same CV, queue line replaced",
    "Only the SQL criterion has Evidence.",
    4,
    0.25,
  ),
  SampleCv(
    "fixture-s04-model-refused-cv.pdf",
    "One-page CV that Redaction refuses",
    "Redaction finds an overlap it cannot resolve, so the model never sees the CV.",
    1,
    None,
    TriageReason.model_input_refused,
  ),
  SampleCv(
    "fixture-s05-live-approved-cv.pdf",
    "Bilingual CV with an extra skills line",
    "Strong, and Guest Review can share it.",
    4,
    0.85,
  ),
  SampleCv(
    "fixture-s05-live-held-cv.pdf",
    "Bilingual CV, employer name overlaps an email",
    "Strong for the model, but Guest Review later refuses to share it.",
    4,
    0.85,
  ),
)
SAMPLE_BY_FILE = {sample.file: sample for sample in SAMPLES}
# The Requisitions the replay tests screen these PDFs against, best match first.
SAMPLE_FITS = (RECONCILIATION, CASE_SYSTEMS, OPERATIONS)


def requisitions_in_scope(account: Account) -> tuple[Requisition, ...]:
  return tuple(
    r
    for r in REQUISITIONS
    if r.tenant == account.tenant and (account.pod is None or r.pod == account.pod)
  )


def sample_fit(account: Account) -> Requisition | None:
  scope = requisitions_in_scope(account)
  return next((r for r in SAMPLE_FITS if r in scope), None)
