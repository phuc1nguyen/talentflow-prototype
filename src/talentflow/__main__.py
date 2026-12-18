"""Composition root: the only place that wires concrete adapters to the core."""

import json
import secrets
import sys
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from talentflow.adapters.cli.screening.worker import InferenceRoute, run_worker, worker_options
from talentflow.adapters.http.access_log import redact_guest_tokens
from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.intake import RealModelAllowance, configure_intake
from talentflow.adapters.http.scorecards import configure_scorecards
from talentflow.adapters.http.screening import configure_screening
from talentflow.adapters.http.sharing import configure_sharing
from talentflow.adapters.http.telemetry import configure_telemetry
from talentflow.adapters.http.tenancy import configure_tenancy
from talentflow.adapters.identity.tokens import JwtTokenVerifier, KeySet, SigningKey
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.inference.screening.openrouter import OpenRouterInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.panel_sources import ApprovedPanelSources
from talentflow.adapters.postgres.scorecards import PostgresPanels
from talentflow.adapters.postgres.screening import (
  PostgresJobQueue,
  PostgresScreeningReview,
  PostgresTenantQueue,
)
from talentflow.adapters.postgres.screening_handoff import (
  HandedOffInputs,
  HandedOffSubjects,
  hand_off_to_screening,
)
from talentflow.adapters.postgres.sharing import SharingStore
from talentflow.adapters.postgres.shortlists import PostgresApprovedShortlists
from talentflow.adapters.postgres.shortlists.approval import PostgresShortlistApprovals
from talentflow.adapters.postgres.tenancy.switch import PostgresAiScoringSwitch
from talentflow.adapters.telemetry.guarded import GuardedSink
from talentflow.adapters.telemetry.json_lines import JsonLinesSink
from talentflow.config import Settings
from talentflow.core.screening.inference import Inference
from talentflow.core.screening.model import ScoringModel
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import ConfidentialityTier


def _load_signing_key(path: Path, key_set: KeySet, kind: str) -> SigningKey:
  """`kind` is `guest`, `recruiter` or `admin`, which names the settings in an error."""
  setting = f"{kind.upper()}_SIGNING_KEY_PATH"
  try:
    private = load_pem_private_key(path.read_bytes(), password=None)
  except (OSError, ValueError, TypeError) as error:
    raise ValueError(f"Cannot load the {kind} signing key at {setting}") from error
  if not isinstance(private, Ed25519PrivateKey):
    raise ValueError(f"The {kind} signing key must be Ed25519")
  key = SigningKey(private)
  if key.kid not in {public.kid for public in key_set.keys}:
    raise ValueError(f"The {kind} signing key must match {kind.upper()}_TOKEN_KEYS")
  return key


@contextmanager
def _telemetry(path: Path) -> Generator[EventSink]:
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a", encoding="utf-8")
  except OSError:
    raise ValueError(f"Cannot append telemetry to TELEMETRY_PATH {path}") from None
  with stream:
    yield JsonLinesSink(stream)


def build_app(settings: Settings, events: EventSink) -> FastAPI:
  """Every module's pages, backed by Postgres. Sharing and Scorecards sign guest links and the
  sign-in page signs demo accounts' recruiter and Admin tokens, so all three signing keys are
  needed as well as the public keys every token is verified with."""
  database_url, guest_path = settings.database_url, settings.guest_signing_key_path
  recruiter_path, admin_path = settings.recruiter_signing_key_path, settings.admin_signing_key_path
  recruiter_keys, guest_keys = settings.recruiter_token_keys, settings.guest_token_keys
  admin_keys = settings.admin_token_keys
  if database_url is None:
    raise ValueError("Set DATABASE_URL to the migrated application login")
  if (
    guest_path is None
    or recruiter_path is None
    or admin_path is None
    or recruiter_keys is None
    or guest_keys is None
    or admin_keys is None
  ):
    raise ValueError(
      "Set RECRUITER_TOKEN_KEYS, GUEST_TOKEN_KEYS, ADMIN_TOKEN_KEYS, RECRUITER_SIGNING_KEY_PATH,"
      " GUEST_SIGNING_KEY_PATH and ADMIN_SIGNING_KEY_PATH, which `just dev` sets"
    )
  guest_key = _load_signing_key(guest_path, guest_keys, "guest")
  recruiter_key = _load_signing_key(recruiter_path, recruiter_keys, "recruiter")
  admin_key = _load_signing_key(admin_path, admin_keys, "admin")
  try:
    database = Database(database_url.get_secret_value())
  except ValueError, SQLAlchemyError:
    raise ValueError("DATABASE_URL must connect as the migrated application login") from None

  @asynccontextmanager
  async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    try:
      yield
    finally:
      database.dispose()

  events = GuardedSink(events)
  tokens = JwtTokenVerifier(
    recruiter_keys=recruiter_keys, guest_keys=guest_keys, admin_keys=admin_keys
  )
  app = create_app(
    tokens=tokens, recruiter_key=recruiter_key, admin_key=admin_key, lifespan=lifespan
  )
  intake = IntakeStore(database, hand_off_to_screening(events))
  configure_intake(app, store=intake, real_model=_real_model_allowance(settings))
  configure_screening(
    app,
    PostgresScreeningReview(database, events),
    approvals=PostgresShortlistApprovals(database, events),
    queue=PostgresJobQueue(database),
    subjects=HandedOffSubjects(intake),
    tenant_queue=PostgresTenantQueue(database, events),
  )
  shortlists = PostgresApprovedShortlists(database)
  configure_sharing(
    app, shortlists=shortlists, store=SharingStore(database, events), guest_key=guest_key
  )
  panels = PostgresPanels(database, events)
  configure_scorecards(
    app,
    sources=ApprovedPanelSources(shortlists),
    panels=panels,
    guests=panels,
    guest_key=guest_key,
  )
  configure_telemetry(app, settings.telemetry_path)
  configure_tenancy(app, PostgresAiScoringSwitch(database, events))
  return app


def main() -> None:
  if "--dump-openapi" in sys.argv[1:]:
    print(json.dumps(create_app().openapi(), indent=2))
    return

  try:
    settings = Settings()
    if sys.argv[1:2] == ["--worker"]:
      sys.exit(_run_screening_worker(settings, sys.argv[2:]))
    redact_guest_tokens()
    with _telemetry(settings.telemetry_path) as events:
      uvicorn.run(build_app(settings, events), host=settings.host, port=settings.port)
  except ValueError as error:
    sys.exit(str(error))


def _real_model_allowance(settings: Settings) -> RealModelAllowance | None:
  if settings.openrouter_api_key is None:
    return None
  key = settings.visitor_hash_key
  return RealModelAllowance(
    key.get_secret_value().encode() if key is not None else secrets.token_bytes(32),
    settings.real_model_daily_per_visitor,
    settings.real_model_daily_total,
  )


def screening_route(settings: Settings) -> InferenceRoute:
  """Only a job that asked for the real model leaves the process, and never at Tier 3 or higher;
  without `OPENROUTER_API_KEY`, nothing does."""
  local = DeterministicInference()
  if settings.openrouter_api_key is None:
    return lambda _data: local
  external = OpenRouterInference(
    settings.openrouter_api_key.get_secret_value(),
    settings.openrouter_model,
    settings.openrouter_spend_limit_usd,
  )

  def route(data: ScreeningInput) -> Inference:
    sends = data.model is ScoringModel.real and data.tier < ConfidentialityTier.exec_band_l9
    return external if sends else local

  return route


def _run_screening_worker(settings: Settings, argv: list[str]) -> int:
  options = worker_options(argv)
  if settings.database_url is None:
    raise ValueError("The worker requires DATABASE_URL for the migrated application login")
  try:
    database = Database(settings.database_url.get_secret_value())
  except ValueError, SQLAlchemyError:
    raise ValueError("The worker requires the migrated application login") from None
  try:
    with _telemetry(settings.telemetry_path) as sink:
      events = GuardedSink(sink)
      inputs = HandedOffInputs(database)
      queue = PostgresJobQueue(database)
      return run_worker(queue, inputs, screening_route(settings), options, events)
  finally:
    database.dispose()


if __name__ == "__main__":
  main()
