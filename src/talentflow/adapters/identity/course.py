"""The synthetic actor registry and local bootstrap-to-session exchange."""

import hashlib
import json
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from types import MappingProxyType
from typing import Annotated, Literal

import jwt
from pydantic import BaseModel, ConfigDict, Field

from talentflow.adapters.identity.tokens import ALGORITHM, ISSUER, SigningKey, sign_claims
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ReviewerActorScope,
  TenantId,
)

COURSE_AUDIENCE = "talentflow-course-session"
COURSE_SESSION_TTL = timedelta(minutes=15)
SILICO = TenantId("ten_silico")
CARBON_BANK = TenantId("ten_carbon_bank")
REFERENCE_POD = ClientPodId("pod_7p2m")
OTHER_POD = ClientPodId("pod_8v6n")

type CourseScope = RecruiterScope | ReviewerActorScope


@dataclass(frozen=True)
class CourseActor:
  actor_id: ActorId
  scope: CourseScope


def _recruiter(actor_id: str, tenant: TenantId, clearance: int, *pods: ClientPodId) -> CourseActor:
  return CourseActor(
    ActorId(actor_id), RecruiterScope(tenant, frozenset(pods), ConfidentialityTier(clearance))
  )


def _reviewer(actor_id: str) -> CourseActor:
  actor = ActorId(actor_id)
  return CourseActor(actor, ReviewerActorScope(CARBON_BANK, actor))


DEMO_ACTORS: Mapping[str, CourseActor] = MappingProxyType(
  {
    "SI_RECRUITER": _recruiter("act_2c7hn5q8", SILICO, 2, REFERENCE_POD),
    "SI_RECRUITER_OTHER_POD": _recruiter("act_9k2mz7r6", SILICO, 2, OTHER_POD),
    "SI_NO_POD": _recruiter("act_6c4md2k7", SILICO, 2),
    "CB_T3": _recruiter("act_4d7yr5v2", CARBON_BANK, 3),
    "CB_T2": _recruiter("act_5y4js6t8", CARBON_BANK, 2),
    "CB_DEBRIEF": _recruiter("act_5r8kn2w7", CARBON_BANK, 2),
    "CB_REVIEWER_A": _reviewer("act_3r8xn2q6"),
    "CB_REVIEWER_B": _reviewer("act_8j3kv5t1"),
    "CB_UNASSIGNED": _reviewer("act_6p9mv4g2"),
  }
)


@dataclass(frozen=True)
class CourseSession[ScopeT: CourseScope]:
  actor_id: ActorId
  scope: ScopeT
  sid: str


class CourseClaims(BaseModel):
  model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

  iss: Literal["talentflow"]
  aud: Literal["talentflow-course-session"]
  purpose: Literal["course_actor"]
  actor_id: str
  tenant_id: str
  sid: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]
  iat: int
  exp: int


def _write_credentials(path: Path, credentials: dict[str, str]) -> None:
  path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
  with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False) as f:
    json.dump(credentials, f, indent=2)
    f.write("\n")
    f.close()
    os.replace(f.name, path)


class CourseSessions:
  def __init__(self, key: SigningKey, credentials_path: Path) -> None:
    self._key = key
    self._verification_key = key.private.public_key()
    self._actors = {actor.actor_id.value: actor for actor in DEMO_ACTORS.values()}
    self._lock = Lock()
    credentials = {alias: secrets.token_urlsafe(32) for alias in DEMO_ACTORS}
    self._pending = {
      hashlib.sha256(code.encode()).digest(): DEMO_ACTORS[alias]
      for alias, code in credentials.items()
    }
    _write_credentials(credentials_path, credentials)

  def exchange(self, credential: str) -> str | None:
    if len(credential) != 43 or not credential.isascii():
      return None
    with self._lock:
      actor = self._pending.pop(hashlib.sha256(credential.encode()).digest(), None)
    if actor is None:
      return None
    now = datetime.now(UTC)
    claims = CourseClaims(
      iss=ISSUER,
      aud=COURSE_AUDIENCE,
      purpose="course_actor",
      actor_id=actor.actor_id.value,
      tenant_id=actor.scope.tenant.value,
      sid=secrets.token_urlsafe(32),
      iat=int(now.timestamp()),
      exp=int((now + COURSE_SESSION_TTL).timestamp()),
    )
    return sign_claims(self._key, claims.model_dump())

  def verify(self, token: str) -> CourseSession[CourseScope] | None:
    try:
      if jwt.get_unverified_header(token).get("kid") != self._key.kid:
        return None
      payload = jwt.decode(
        token,
        self._verification_key,
        algorithms=[ALGORITHM],
        issuer=ISSUER,
        audience=COURSE_AUDIENCE,
        options={"require": list(CourseClaims.model_fields), "strict_aud": True},
      )
      claims = CourseClaims.model_validate(payload)
    except jwt.InvalidTokenError, ValueError:
      return None

    actor = self._actors.get(claims.actor_id)
    if actor is None or actor.scope.tenant.value != claims.tenant_id:
      return None
    if not 0 < claims.exp - claims.iat <= COURSE_SESSION_TTL.total_seconds():
      return None
    return CourseSession(actor.actor_id, actor.scope, claims.sid)
