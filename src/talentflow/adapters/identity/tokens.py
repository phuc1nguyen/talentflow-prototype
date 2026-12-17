"""Recruiter, Admin and guest tokens: Ed25519 JWTs, one key set and one audience per kind.

This module is the only place that knows the wire format, both ways: `JwtTokenVerifier` reads it,
and `sign_recruiter`, `sign_admin`, `sign_guest` and `sign_scorecard_guest` write it.
"""

import base64
import binascii
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, Self

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from talentflow.core.identity import (
  GUEST_REVIEW_LINK_LIFETIME_MAX,
  Admin,
  GuestReviewLinkId,
  PanelReviewer,
  Recruiter,
  Rejection,
  Reviewer,
  ShortlistReviewer,
)
from talentflow.core.tenancy import (
  ActorId,
  AdminScope,
  AssignmentId,
  AssignmentScope,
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
ADMIN_AUDIENCE = "talentflow-admin"
RECRUITER_LIFETIME = timedelta(hours=8)
ADMIN_LIFETIME = timedelta(hours=8)
LEEWAY_SECONDS = 30
RECRUITER_CLAIMS = ("iss", "aud", "iat", "exp", "sub", "tenant_id", "pod_ids", "clearance")
GUEST_CLAIMS = ("iss", "aud", "iat", "exp", "jti", "tenant_id")
ADMIN_CLAIMS = ("iss", "aud", "iat", "exp", "sub", "tenant_id")
type Audience = Literal["talentflow", "talentflow-guest", "talentflow-admin"]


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


def sign_admin(key: SigningKey, admin: Admin, *, lifetime: timedelta) -> str:
  issued_at = datetime.now(UTC)
  return sign_claims(
    key,
    {
      "iss": ISSUER,
      "aud": ADMIN_AUDIENCE,
      "iat": int(issued_at.timestamp()),
      "exp": int((issued_at + lifetime).timestamp()),
      "sub": admin.actor.value,
      "tenant_id": admin.scope.tenant.value,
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
  """A Guest Review Link's token for one Shortlist (05). `ValueError` past
  `GUEST_REVIEW_LINK_LIFETIME_MAX`, so no issuer can write a token the verifier would refuse."""
  claims = {
    "jti": link.value,
    "tenant_id": scope.tenant.value,
    "shortlist_id": scope.shortlist.value,
  }
  return _sign_guest(key, claims, lifetime, issued_at)


def sign_scorecard_guest(
  key: SigningKey,
  scope: AssignmentScope,
  *,
  lifetime: timedelta = GUEST_REVIEW_LINK_LIFETIME_MAX,
  issued_at: datetime | None = None,
) -> str:
  """A scorecard grant's token for one Panel assignment (07). The assignment id is the grant, so
  it is both `jti` and `assignment_id`. `ValueError` past `GUEST_REVIEW_LINK_LIFETIME_MAX`."""
  assignment = scope.assignment.value
  claims = {"jti": assignment, "tenant_id": scope.tenant.value, "assignment_id": assignment}
  return _sign_guest(key, claims, lifetime, issued_at)


def _sign_guest(
  key: SigningKey, claims: Mapping[str, str], lifetime: timedelta, issued_at: datetime | None
) -> str:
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
      **claims,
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


class AdminClaims(BaseModel):
  model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

  iss: str
  aud: str
  iat: int
  exp: int
  sub: str
  tenant_id: str


class GuestClaims(BaseModel):
  model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

  iss: str
  aud: str
  iat: int
  exp: int
  jti: str
  tenant_id: str


class ShortlistClaims(GuestClaims):
  shortlist_id: str


class AssignmentClaims(GuestClaims):
  assignment_id: str


# Each model forbids the other's scope claim, so a token with both, or neither, matches no model.
GUEST_SCOPES: TypeAdapter[ShortlistClaims | AssignmentClaims] = TypeAdapter(
  ShortlistClaims | AssignmentClaims
)


class JwtTokenVerifier:
  def __init__(self, *, recruiter_keys: KeySet, guest_keys: KeySet, admin_keys: KeySet) -> None:
    self.recruiter_keys = _verification_keys(recruiter_keys)
    self.guest_keys = _verification_keys(guest_keys)
    self.admin_keys = _verification_keys(admin_keys)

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

  def admin(self, token: str) -> Admin | Rejection:
    payload = _decode(token, self.admin_keys, ADMIN_AUDIENCE, ADMIN_CLAIMS)
    if isinstance(payload, Rejection):
      return payload
    try:
      claims = AdminClaims.model_validate(payload)
      return Admin(actor=ActorId(claims.sub), scope=AdminScope(TenantId(claims.tenant_id)))
    except ValueError:
      return Rejection.bad_claims

  def reviewer(self, token: str) -> Reviewer | Rejection:
    payload = _decode(token, self.guest_keys, GUEST_AUDIENCE, GUEST_CLAIMS)
    if isinstance(payload, Rejection):
      return payload
    try:
      claims = GUEST_SCOPES.validate_python(payload)
      tenant = TenantId(claims.tenant_id)
      expires_at = datetime.fromtimestamp(claims.exp, UTC)
      reviewer: Reviewer
      match claims:
        case ShortlistClaims():
          scope = ShortlistScope(tenant, ShortlistId(claims.shortlist_id))
          reviewer = ShortlistReviewer(GuestReviewLinkId(claims.jti), scope, expires_at)
        case AssignmentClaims():
          if claims.jti != claims.assignment_id:
            return Rejection.bad_claims
          scope = AssignmentScope(tenant, AssignmentId(claims.assignment_id))
          reviewer = PanelReviewer(scope, expires_at)
    except ValueError:
      return Rejection.bad_claims
    if timedelta(seconds=claims.exp - claims.iat) > GUEST_REVIEW_LINK_LIFETIME_MAX:
      return Rejection.too_long_lived
    return reviewer


def _verification_keys(key_set: KeySet) -> Mapping[str, Ed25519PublicKey]:
  return {key.kid: key.verification_key() for key in key_set.keys}


def _decode(
  token: str,
  keys: Mapping[str, Ed25519PublicKey],
  audience: Audience,
  required: tuple[str, ...],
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
      leeway=LEEWAY_SECONDS,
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
