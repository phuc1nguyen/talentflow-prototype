"""Composition root: the only place that wires concrete adapters to the core."""

import json
import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import RefuseAllTokens
from talentflow.adapters.http.course_security import CourseBrowser
from talentflow.adapters.http.intake import configure_intake
from talentflow.adapters.http.scorecards import configure_scorecards
from talentflow.adapters.http.screening import configure_screening
from talentflow.adapters.http.sharing import configure_sharing
from talentflow.adapters.identity.course import CourseSessions
from talentflow.adapters.identity.tokens import JwtTokenVerifier, KeySet, SigningKey
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.scorecards import PostgresScorecards
from talentflow.adapters.postgres.screening import PostgresJobQueue, PostgresScreeningReview
from talentflow.adapters.postgres.sharing import SharingStore
from talentflow.adapters.postgres.shortlists import PostgresApprovedShortlists
from talentflow.adapters.postgres.shortlists.approval import PostgresShortlistApprovals
from talentflow.config import Settings
from talentflow.core.identity import TokenVerifier

LOCAL_KEYS = Path(".keys")


def token_verifier(settings: Settings) -> TokenVerifier:
  match settings.recruiter_token_keys, settings.guest_token_keys:
    case KeySet() as recruiter_keys, KeySet() as guest_keys:
      return JwtTokenVerifier(recruiter_keys=recruiter_keys, guest_keys=guest_keys)
    case _:
      return RefuseAllTokens()


def _load_signing_key(path: Path, key_set: KeySet, *, family: str) -> SigningKey:
  try:
    private = load_pem_private_key(path.read_bytes(), password=None)
  except (OSError, ValueError, TypeError) as error:
    raise ValueError(f"Cannot load the local {family} signing key") from error
  if not isinstance(private, Ed25519PrivateKey):
    raise ValueError(f"The local {family} signing key must be Ed25519")
  key = SigningKey(private)
  if key.kid not in {public.kid for public in key_set.keys}:
    raise ValueError(f"The local {family} signing key must match its JWKS")
  return key


def build_app(settings: Settings, *, local_keys: Path = LOCAL_KEYS) -> FastAPI:
  tokens = token_verifier(settings)
  if not settings.local_demo_mode:
    return create_app(tokens=tokens)
  recruiter_keys = settings.recruiter_token_keys
  guest_keys = settings.guest_token_keys
  guest_path = settings.guest_signing_key_path
  database_url = settings.database_url
  if recruiter_keys is None or guest_keys is None or guest_path is None or database_url is None:
    raise ValueError("Local demo mode requires a database URL and both signing key families")
  if {key.kid for key in recruiter_keys.keys} & {key.kid for key in guest_keys.keys}:
    raise ValueError("Local recruiter and guest signing key families must be distinct")
  recruiter_key = _load_signing_key(
    local_keys / "recruiter.pem", recruiter_keys, family="recruiter"
  )
  guest_key = _load_signing_key(guest_path, guest_keys, family="guest")
  try:
    database = Database(database_url.get_secret_value())
  except ValueError, SQLAlchemyError:
    raise ValueError(
      "The local database URL must connect as the migrated application login"
    ) from None

  @asynccontextmanager
  async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    try:
      yield
    finally:
      database.dispose()

  try:
    authority = settings.host if settings.port == 80 else f"{settings.host}:{settings.port}"
    sessions = CourseSessions(recruiter_key, local_keys / "course-credentials.json")
    app = create_app(
      tokens=tokens, course=CourseBrowser(f"http://{authority}", sessions), lifespan=lifespan
    )
    queue = PostgresJobQueue(database)
    configure_intake(app, store=IntakeStore(database, queue), queue=queue)
    configure_screening(
      app, PostgresScreeningReview(database), approvals=PostgresShortlistApprovals(database)
    )
    configure_scorecards(app, PostgresScorecards(database))
    configure_sharing(
      app,
      shortlists=PostgresApprovedShortlists(database),
      store=SharingStore(database),
      guest_key=guest_key,
    )
  except BaseException:
    database.dispose()
    raise
  return app


def main() -> None:
  if "--dump-openapi" in sys.argv[1:]:
    print(json.dumps(create_app().openapi(), indent=2))
    return

  try:
    settings = Settings()
    if sys.argv[1:2] == ["--worker"]:
      sys.exit(_run_screening_worker(settings, sys.argv[2:]))
    if settings.local_demo_mode:
      run_course_listener(settings)
    else:
      uvicorn.run(build_app(settings), host=settings.host, port=settings.port)
  except ValueError as error:
    sys.exit(str(error))


def _run_screening_worker(settings: Settings, argv: list[str]) -> int:
  options = worker_options(argv)
  if settings.database_url is None:
    raise ValueError("The worker requires DATABASE_URL for the migrated application login")
  try:
    database = Database(settings.database_url.get_secret_value())
  except ValueError, SQLAlchemyError:
    raise ValueError("The worker requires the migrated application login") from None
  queue = PostgresJobQueue(database)
  try:
    return run_worker(queue, IntakeStore(database, queue), DeterministicInference(), options)
  finally:
    database.dispose()


def run_course_listener(settings: Settings) -> None:
  import fcntl

  LOCAL_KEYS.mkdir(mode=0o700, exist_ok=True)
  lock_path = LOCAL_KEYS / "course-listener.lock"
  with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600), "r+") as lock:
    try:
      fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
      raise ValueError("A course listener is already running in this checkout") from None
    uvicorn.run(
      build_app(settings),
      host=settings.host,
      port=settings.port,
      workers=1,
      proxy_headers=False,
      access_log=False,
    )


if __name__ == "__main__":
  main()
