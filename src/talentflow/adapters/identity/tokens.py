"""Recruiter and guest tokens: Ed25519 JWTs, one key set and one audience per kind.

This module is the only place that knows the wire format, both ways: `JwtTokenVerifier` reads it,
and `sign_recruiter` and `sign_guest` write it.
"""

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, Self

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from talentflow.core.identity import (
  GUEST_REVIEW_LINK_LIFETIME_MAX,
  GuestReviewLinkId,
  Recruiter,
  Rejection,
  Reviewer,
)
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

ALGORITHM = "EdDSA"
ISSUER = "talentflow"
RECRUITER_AUDIENCE = "talentflow"
GUEST_AUDIENCE = "talentflow-guest"
GUEST_SESSION_AUDIENCE = "talentflow-guest-session"
GUEST_SESSION_TTL = timedelta(minutes=15)
RECRUITER_LIFETIME = timedelta(hours=8)
LEEWAY_SECONDS = 30
RECRUITER_CLAIMS = ("iss", "aud", "iat", "exp", "sub", "tenant_id", "pod_ids", "clearance")
GUEST_CLAIMS = ("iss", "aud", "iat", "exp", "jti", "tenant_id", "shortlist_id")
type Audience = Literal["talentflow", "talentflow-guest", "talentflow-guest-session"]
GUEST_SESSION_CLAIMS = ("iss", "aud", "iat", "exp", "purpose", "tenant_id", "shortlist_id", "sid")


def base64url(data: bytes) -> str:
  return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def base64url_decode(text: str) -> bytes:
  return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def thumbprint(x: str) -> str:
  """RFC 7638 thumbprint of an Ed25519 public key, used as its `kid`."""
  members = json.dumps({"crv": "Ed25519", "kty": "OKP", "x": x}, separators=(",", ":"))
  return base64url(hashlib.sha256(members.encode()).digest())


def public_key_x(x: str) -> str:
  try:
    raw = base64url_decode(x)
  except binascii.Error as error:
    raise ValueError("x is not base64url") from error
  if len(raw) != 32 or base64url(raw) != x:
    raise ValueError("x is not the unpadded base64url of a 32-byte Ed25519 public key")
  return x


class PublicKey(BaseModel):
  """One Ed25519 verification key (RFC 8037) whose `kid` is its thumbprint."""

  model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

  kty: Literal["OKP"]
  crv: Literal["Ed25519"]
  x: Annotated[str, AfterValidator(public_key_x)]
  kid: str
  alg: Literal["EdDSA"]
  use: Literal["sig"]

  @model_validator(mode="after")
  def kid_is_the_thumbprint(self) -> Self:
    if self.kid != thumbprint(self.x):
      raise ValueError("kid must be the RFC 7638 thumbprint of x")
    return self

  def verification_key(self) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(base64url_decode(self.x))


class KeySet(BaseModel):
  """A JWKS: one key, or two during a rotation."""

  model_config = ConfigDict(frozen=True, extra="forbid")

  keys: Annotated[tuple[PublicKey, ...], Field(min_length=1)]

  @model_validator(mode="after")
  def kids_are_unique(self) -> Self:
    if len({key.kid for key in self.keys}) != len(self.keys):
      raise ValueError("Each key in a key set needs its own kid")
    return self


@dataclass(frozen=True)
class SigningKey:
  private: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)

  @property
  def x(self) -> str:
    return base64url(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))

  @property
  def kid(self) -> str:
    return thumbprint(self.x)

  def key_set(self) -> KeySet:
    return KeySet(
      keys=(PublicKey(kty="OKP", crv="Ed25519", x=self.x, kid=self.kid, alg="EdDSA", use="sig"),)
    )


def sign_recruiter(key: SigningKey, recruiter: Recruiter, *, lifetime: timedelta) -> str:
  issued_at = datetime.now(UTC)
  scope = recruiter.scope
  return sign_claims(
    key,
    {
      "iss": ISSUER,
      "aud": RECRUITER_AUDIENCE,
      "iat": int(issued_at.timestamp()),
      "exp": int((issued_at + lifetime).timestamp()),
      "sub": recruiter.actor.value,
      "tenant_id": scope.tenant.value,
      "pod_ids": sorted(pod.value for pod in scope.pods),
      "clearance": scope.clearance.value,
    },
  )


def sign_guest(
  key: SigningKey,
  link: GuestReviewLinkId,
  scope: ShortlistScope,
  *,
  lifetime: timedelta = GUEST_REVIEW_LINK_LIFETIME_MAX,
  issued_at: datetime | None = None,
) -> str:
  """`ValueError` past `GUEST_REVIEW_LINK_LIFETIME_MAX`, so no issuer can write a token the verifier
  would refuse."""
  if lifetime > GUEST_REVIEW_LINK_LIFETIME_MAX:
    hours = GUEST_REVIEW_LINK_LIFETIME_MAX / timedelta(hours=1)
    raise ValueError(f"A guest token lives at most {hours:g} hours, got {lifetime}")
  issued_at = issued_at if issued_at is not None else datetime.now(UTC)
  return sign_claims(
    key,
    {
      "iss": ISSUER,
      "aud": GUEST_AUDIENCE,
      "iat": int(issued_at.timestamp()),
      "exp": int((issued_at + lifetime).timestamp()),
      "jti": link.value,
      "tenant_id": scope.tenant.value,
      "shortlist_id": scope.shortlist.value,
    },
  )


def sign_claims(key: SigningKey, claims: Mapping[str, object]) -> str:
  """Signs anything, valid or not."""
  return jwt.encode(dict(claims), key.private, algorithm=ALGORITHM, headers={"kid": key.kid})


class RecruiterClaims(BaseModel):
  model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

  iss: str
  aud: str
  iat: int
  exp: int
  sub: str
  tenant_id: str
  pod_ids: list[str]
  clearance: int


class GuestClaims(BaseModel):
  model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

  iss: str
  aud: str
  iat: int
  exp: int
  jti: str
  tenant_id: str
  shortlist_id: str


class GuestSessionClaims(BaseModel):
  model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

  iss: str
  aud: str
  iat: int
  exp: int
  purpose: Literal["guest_continuation"]
  tenant_id: str
  shortlist_id: str
  sid: str


@dataclass(frozen=True)
class GuestContinuation:
  scope: ShortlistScope
  handle: str = field(repr=False)


def sign_guest_session(
  key: SigningKey, session: GuestContinuation, *, issued_at: datetime, expires_at: datetime
) -> str:
  return sign_claims(
    key,
    {
      "iss": ISSUER,
      "aud": GUEST_SESSION_AUDIENCE,
      "purpose": "guest_continuation",
      "iat": int(issued_at.timestamp()),
      "exp": int(expires_at.timestamp()),
      "tenant_id": session.scope.tenant.value,
      "shortlist_id": session.scope.shortlist.value,
      "sid": session.handle,
    },
  )


def verify_guest_session(key: SigningKey, token: str) -> GuestContinuation | Rejection:
  payload = _decode(
    token,
    {key.kid: key.private.public_key()},
    GUEST_SESSION_AUDIENCE,
    GUEST_SESSION_CLAIMS,
    leeway=0,
  )
  if isinstance(payload, Rejection):
    return payload
  try:
    claims = GuestSessionClaims.model_validate(payload)
    if not 0 < claims.exp - claims.iat <= GUEST_SESSION_TTL.total_seconds() or not re.fullmatch(
      r"[A-Za-z0-9_-]{43}", claims.sid
    ):
      return Rejection.bad_claims
    return GuestContinuation(
      ShortlistScope(TenantId(claims.tenant_id), ShortlistId(claims.shortlist_id)), claims.sid
    )
  except ValueError:
    return Rejection.bad_claims


class JwtTokenVerifier:
  def __init__(self, *, recruiter_keys: KeySet, guest_keys: KeySet) -> None:
    self.recruiter_keys: Mapping[str, Ed25519PublicKey] = {
      key.kid: key.verification_key() for key in recruiter_keys.keys
    }
    self.guest_keys: Mapping[str, Ed25519PublicKey] = {
      key.kid: key.verification_key() for key in guest_keys.keys
    }

  def recruiter(self, token: str) -> Recruiter | Rejection:
    payload = _decode(token, self.recruiter_keys, RECRUITER_AUDIENCE, RECRUITER_CLAIMS)
    if isinstance(payload, Rejection):
      return payload
    try:
      claims = RecruiterClaims.model_validate(payload)
      return Recruiter(
        actor=ActorId(claims.sub),
        scope=RecruiterScope(
          tenant=TenantId(claims.tenant_id),
          pods=frozenset(ClientPodId(pod) for pod in claims.pod_ids),
          clearance=ConfidentialityTier(claims.clearance),
        ),
      )
    except ValueError:
      return Rejection.bad_claims

  def reviewer(self, token: str) -> Reviewer | Rejection:
    payload = _decode(token, self.guest_keys, GUEST_AUDIENCE, GUEST_CLAIMS)
    if isinstance(payload, Rejection):
      return payload
    try:
      claims = GuestClaims.model_validate(payload)
      reviewer = Reviewer(
        link=GuestReviewLinkId(claims.jti),
        scope=ShortlistScope(
          tenant=TenantId(claims.tenant_id), shortlist=ShortlistId(claims.shortlist_id)
        ),
        expires_at=datetime.fromtimestamp(claims.exp, UTC),
      )
    except ValueError:
      return Rejection.bad_claims
    if timedelta(seconds=claims.exp - claims.iat) > GUEST_REVIEW_LINK_LIFETIME_MAX:
      return Rejection.too_long_lived
    return reviewer


def _decode(
  token: str,
  keys: Mapping[str, Ed25519PublicKey],
  audience: Audience,
  required: tuple[str, ...],
  *,
  leeway: int = LEEWAY_SECONDS,
) -> Mapping[str, object] | Rejection:
  try:
    kid = jwt.get_unverified_header(token).get("kid")
  except jwt.InvalidTokenError:
    return Rejection.malformed
  key = keys.get(kid) if isinstance(kid, str) else None
  if key is None:
    return Rejection.unknown_key
  try:
    return jwt.decode(
      token,
      key,
      algorithms=[ALGORITHM],
      audience=audience,
      issuer=ISSUER,
      leeway=leeway,
      options={"require": list(required), "strict_aud": True},
    )
  except jwt.ExpiredSignatureError:
    return Rejection.expired
  except jwt.InvalidAudienceError:
    return Rejection.wrong_audience
  except jwt.InvalidSignatureError, jwt.InvalidAlgorithmError:
    return Rejection.bad_signature
  except jwt.DecodeError:
    return Rejection.malformed
  except jwt.InvalidTokenError:
    return Rejection.bad_claims
