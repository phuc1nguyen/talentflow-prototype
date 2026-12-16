"""Shared test helpers: Postgres cluster and databases the fixtures yield, migrating them, and the
synthetic Tenants, Client Pods, actors and rows the tests seed."""

import json
import uuid
from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit, urlunsplit

import pytest
import sqlalchemy
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Connection
from sqlalchemy.pool import NullPool

from talentflow.adapters.http.auth import RECRUITER_COOKIE
from talentflow.adapters.identity.tokens import SigningKey, sign_recruiter
from talentflow.adapters.postgres import sqlalchemy_url
from talentflow.config import Settings
from talentflow.core.identity import Recruiter
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ReviewerActorScope,
  TenantId,
)

ROOT = Path(__file__).parents[1]
SAMPLE_CVS = ROOT / "src" / "talentflow" / "adapters" / "http" / "intake" / "sample_cvs"
TEMPLATE = "talentflow_template"
OWNER = "talentflow_owner"
APP_LOGIN = "talentflow_tester"
PASSWORD = "synthetic"


@contextmanager
def autocommit(database_url: str) -> Generator[Connection]:
  engine = sqlalchemy.create_engine(
    sqlalchemy_url(database_url), isolation_level="AUTOCOMMIT", poolclass=NullPool
  )
  try:
    with engine.connect() as connection:
      yield connection
  finally:
    engine.dispose()


@dataclass(frozen=True)
class Cluster:
  superuser_url: str

  def url(self, database: str, *, login: str | None = None) -> str:
    parts = urlsplit(self.superuser_url)
    netloc = parts.netloc if login is None else f"{login}:{PASSWORD}@{parts.hostname}:{parts.port}"
    return urlunsplit(parts._replace(netloc=netloc, path=f"/{database}"))

  def create_database(self, name: str, *, template: str | None = None) -> None:
    copy = f" TEMPLATE {template}" if template else ""
    with autocommit(self.superuser_url) as superuser:
      superuser.execute(sqlalchemy.text(f"CREATE DATABASE {name} OWNER {OWNER}{copy}"))

  def migrated_database(self) -> Postgres:
    """A fresh database copied from the migrated template."""
    name = f"test_{uuid.uuid4().hex}"
    self.create_database(name, template=TEMPLATE)
    return Postgres(
      superuser_url=self.url(name),
      owner_url=self.url(name, login=OWNER),
      app_url=self.url(name, login=APP_LOGIN),
    )


@dataclass(frozen=True)
class Postgres:
  superuser_url: str
  owner_url: str
  app_url: str

  def bypassing_rls(self) -> AbstractContextManager[Connection]:
    return autocommit(self.superuser_url)

  def owner(self) -> AbstractContextManager[Connection]:
    return autocommit(self.owner_url)

  def app_without_scope(self) -> AbstractContextManager[Connection]:
    return autocommit(self.app_url)


def migrate(database_url: str, revision: str = "head") -> None:
  with pytest.MonkeyPatch.context() as patch:
    patch.setenv("MIGRATION_DATABASE_URL", database_url)
    command.upgrade(Config(ROOT / "alembic.ini"), revision)


def downgrade(database_url: str, revision: str = "base") -> None:
  with pytest.MonkeyPatch.context() as patch:
    patch.setenv("MIGRATION_DATABASE_URL", database_url)
    command.downgrade(Config(ROOT / "alembic.ini"), revision)


SILICO = TenantId("ten_silico")
CARBON_BANK = TenantId("ten_carbon_bank")
ALPHA = ClientPodId("pod_alpha")
BETA = ClientPodId("pod_beta")
SILICO_PODS = [
  {"id": ALPHA.value, "tenant_id": SILICO.value, "name": "Alpha"},
  {"id": BETA.value, "tenant_id": SILICO.value, "name": "Beta"},
]


def recruiter(
  *pods: ClientPodId,
  clearance: ConfidentialityTier = ConfidentialityTier.exec_band_l9,
  tenant: TenantId = SILICO,
) -> RecruiterScope:
  return RecruiterScope(tenant=tenant, pods=frozenset(pods), clearance=clearance)


REFERENCE_POD = ClientPodId("pod_7p2m")
OTHER_POD = ClientPodId("pod_8v6n")


@dataclass(frozen=True)
class Actor:
  actor_id: ActorId
  scope: RecruiterScope | ReviewerActorScope


def _recruiter(
  actor_id: str,
  tenant: TenantId,
  *pods: ClientPodId,
  clearance: ConfidentialityTier = ConfidentialityTier.restricted,
) -> Actor:
  return Actor(ActorId(actor_id), recruiter(*pods, clearance=clearance, tenant=tenant))


def _reviewer(actor_id: str) -> Actor:
  return Actor(ActorId(actor_id), ReviewerActorScope(CARBON_BANK, ActorId(actor_id)))


ACTORS: Mapping[str, Actor] = MappingProxyType(
  {
    "SI_RECRUITER": _recruiter("act_2c7hn5q8", SILICO, REFERENCE_POD),
    "SI_RECRUITER_OTHER_POD": _recruiter("act_9k2mz7r6", SILICO, OTHER_POD),
    "SI_NO_POD": _recruiter("act_6c4md2k7", SILICO),
    "CB_T3": _recruiter("act_4d7yr5v2", CARBON_BANK, clearance=ConfidentialityTier.exec_band_l9),
    "CB_T2": _recruiter("act_5y4js6t8", CARBON_BANK),
    "CB_DEBRIEF": _recruiter("act_5r8kn2w7", CARBON_BANK),
    "CB_REVIEWER_A": _reviewer("act_3r8xn2q6"),
    "CB_REVIEWER_B": _reviewer("act_8j3kv5t1"),
    "CB_UNASSIGNED": _reviewer("act_6p9mv4g2"),
  }
)

# `continuity` has no label, so the pages show it by its key.
_CRITERIA = [
  {
    "key": "sql",
    "label": "SQL for case reconciliation",
    "points": 25,
    "span": "SQL joins for case reconciliation",
  },
  {
    "key": "queue",
    "label": "Async job queues",
    "points": 35,
    "span": "Hàng đợi bất đồng bộ / async job queue",
  },
  {
    "key": "audit",
    "label": "Audit trail reconciliation",
    "points": 25,
    "span": "Đối soát nhật ký / audit trail reconciliation",
  },
  {"key": "continuity", "points": 15, "span": "Disaster-recovery rehearsal"},
]
_REQUISITIONS = [
  (SILICO, "req_2c7hn5q8", REFERENCE_POD, "Silico case systems specialist"),
  (SILICO, "req_9k2mz7r6", OTHER_POD, "Silico operations analyst"),
  (SILICO, "req_3p7mx6d9", REFERENCE_POD, "Silico data quality specialist"),
  (CARBON_BANK, "req_4d7yr5v2", None, "Carbon Bank reconciliation analyst"),
]


def seed_requisitions(postgres: Postgres) -> None:
  """The two Silico Client Pods and the four Requisitions the screening and intake tests admit
  Candidates to."""
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      sqlalchemy.text("INSERT INTO client_pods (id, tenant_id, name) VALUES (:id, :tenant, :name)"),
      [
        {"id": REFERENCE_POD.value, "tenant": SILICO.value, "name": "Reference Pod"},
        {"id": OTHER_POD.value, "tenant": SILICO.value, "name": "Other Pod"},
      ],
    )
    superuser.execute(
      sqlalchemy.text("""
        INSERT INTO intake_requisitions (tenant_id, id, pod_id, title, policy_version, criteria)
        VALUES (:tenant, :id, :pod, :title, 'bp02-criteria-v1', CAST(:criteria AS jsonb))
      """),
      [
        {
          "tenant": tenant.value,
          "id": requisition,
          "pod": pod and pod.value,
          "title": title,
          "criteria": json.dumps(_CRITERIA),
        }
        for tenant, requisition, pod, title in _REQUISITIONS
      ],
    )


_RUBRIC = [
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


def seed_scorecard_panel(postgres: Postgres) -> None:
  """The completed Carbon Bank interview, its Restricted panel and its two assigned reviewers."""
  key = {
    "tenant": CARBON_BANK.value,
    "panel": "pan_3c6vz8k2",
    "candidate": "cand_6j8pz5m4",
    "rubric": "rub_7c4zk9q2",
  }
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      sqlalchemy.text("""
        INSERT INTO scorecard_panels (
          tenant_id, id, requisition_id, candidate_id, interview_id, completed_at,
          candidate_label, dossier, rubric_id, rubric_revision, criteria, tier, debrief_actor_id,
          required_count
        ) VALUES (
          :tenant, :panel, 'req_7w3vk2r9', :candidate, 'int_2k9qm4v7', :completed_at,
          'Candidate A', :dossier, :rubric, 1, CAST(:criteria AS jsonb), 2, :debrief, 2
        )
      """),
      {
        **key,
        "completed_at": datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        "dossier": (
          "The interview covered how Candidate A verifies a control and addresses operational risk."
        ),
        "criteria": json.dumps(_RUBRIC),
        "debrief": ACTORS["CB_DEBRIEF"].actor_id.value,
      },
    )
    superuser.execute(
      sqlalchemy.text("""
        INSERT INTO scorecard_assignments (
          tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id
        ) VALUES (:tenant, :panel, :candidate, :rubric, 1, :actor)
      """),
      [
        {**key, "actor": ACTORS[alias].actor_id.value}
        for alias in ("CB_REVIEWER_A", "CB_REVIEWER_B")
      ],
    )


@dataclass(frozen=True)
class TokenKeys:
  recruiter: SigningKey
  guest: SigningKey


def app_settings(postgres: Postgres, keys: TokenKeys, key_dir: Path) -> Settings:
  """What `build_app` needs: the app login, both public key sets and both signing keys."""
  pems: dict[str, Path] = {}
  for kind, key in (("guest", keys.guest), ("recruiter", keys.recruiter)):
    pems[kind] = key_dir / f"{kind}.pem"
    pems[kind].write_bytes(
      key.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
    pems[kind].chmod(0o600)
  return Settings(
    recruiter_token_keys=keys.recruiter.key_set(),
    guest_token_keys=keys.guest.key_set(),
    guest_signing_key_path=pems["guest"],
    recruiter_signing_key_path=pems["recruiter"],
    database_url=SecretStr(postgres.app_url),
    openrouter_api_key=None,
  )


def recruiter_token(
  keys: TokenKeys, alias: str, *, lifetime: timedelta = timedelta(hours=1)
) -> str:
  """A recruiter token for one of `ACTORS`, its `sub` the actor id."""
  actor = ACTORS[alias]
  if not isinstance(actor.scope, RecruiterScope):
    raise ValueError(f"{alias} is a panel Reviewer, not a Recruiter")
  return sign_recruiter(keys.recruiter, Recruiter(actor.actor_id, actor.scope), lifetime=lifetime)


def sign_in(browser: TestClient, token: str) -> None:
  """Hold `token` in the recruiter cookie, as a browser does after signing in. Many `ACTORS` are
  not demo accounts, so this sets the cookie rather than picking one on `/sign-in`."""
  browser.cookies.set(RECRUITER_COOKIE, token)
