"""Recruiter and guest tokens: what the verifier accepts, and every way it refuses."""

import base64
import json
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import ValidationError
from support import TokenKeys

from talentflow.adapters.identity.tokens import (
  GuestContinuation,
  JwtTokenVerifier,
  KeySet,
  SigningKey,
  sign_claims,
  sign_guest,
  sign_guest_session,
  sign_recruiter,
  verify_guest_session,
)
from talentflow.core.identity import GuestReviewLinkId, Recruiter, Rejection, Reviewer
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

SCOPE = RecruiterScope(
  tenant=TenantId("ten_silico"),
  pods=frozenset({ClientPodId("pod_alpha"), ClientPodId("pod_beta")}),
  clearance=ConfidentialityTier.restricted,
)
RECRUITER = Recruiter(ActorId("act_2c7hn5q8"), SCOPE)
SHORTLIST = ShortlistScope(tenant=TenantId("ten_silico"), shortlist=ShortlistId("shl_demo"))
LINK = GuestReviewLinkId("grl_demo")
CONTINUATION = GuestContinuation(SHORTLIST, "s" * 43)
HOUR = 3600


def recruiter_claims(**override: object) -> dict[str, object]:
  now = int(time.time())
  return {
    "iss": "talentflow",
    "aud": "talentflow",
    "iat": now,
    "exp": now + HOUR,
    "sub": "act_2c7hn5q8",
    "tenant_id": "ten_silico",
    "pod_ids": ["pod_alpha"],
    "clearance": 2,
  } | override


def guest_claims(**override: object) -> dict[str, object]:
  now = int(time.time())
  return {
    "iss": "talentflow",
    "aud": "talentflow-guest",
    "iat": now,
    "exp": now + HOUR,
    "jti": "grl_demo",
    "tenant_id": "ten_silico",
    "shortlist_id": "shl_demo",
  } | override


def continuation_claims(**override: object) -> dict[str, object]:
  now = int(time.time())
  return {
    "iss": "talentflow",
    "aud": "talentflow-guest-session",
    "iat": now - 5,
    "exp": now + 60,
    "purpose": "guest_continuation",
    "tenant_id": "ten_silico",
    "shortlist_id": "shl_demo",
    "sid": CONTINUATION.handle,
  } | override


def segment(data: Mapping[str, object]) -> str:
  return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


@pytest.fixture
def verifier(token_keys: TokenKeys) -> JwtTokenVerifier:
  return JwtTokenVerifier(
    recruiter_keys=token_keys.recruiter.key_set(), guest_keys=token_keys.guest.key_set()
  )


def test_a_recruiter_token_yields_its_actor_and_scope(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))

  assert verifier.recruiter(token) == RECRUITER


def test_a_guest_token_yields_its_reviewer(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_guest(token_keys.guest, LINK, SHORTLIST, lifetime=timedelta(hours=24))

  reviewer = verifier.reviewer(token)

  assert isinstance(reviewer, Reviewer)
  assert (reviewer.link, reviewer.scope) == (LINK, SHORTLIST)
  assert abs(reviewer.expires_at - (datetime.now(UTC) + timedelta(hours=24))) < timedelta(seconds=5)


def test_a_guest_invitation_uses_supplied_issuance_time(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  issued_at = datetime.now(UTC).replace(microsecond=250_000) - timedelta(hours=1)
  token = sign_guest(
    token_keys.guest, LINK, SHORTLIST, lifetime=timedelta(hours=24), issued_at=issued_at
  )
  reviewer = verifier.reviewer(token)

  assert isinstance(reviewer, Reviewer)
  assert reviewer.expires_at == issued_at.replace(microsecond=0) + timedelta(hours=24)


def test_a_guest_continuation_yields_its_scope_and_handle(token_keys: TokenKeys) -> None:
  now = datetime.now(UTC)
  token = sign_guest_session(
    token_keys.guest, CONTINUATION, issued_at=now, expires_at=now + timedelta(minutes=15)
  )

  result = verify_guest_session(token_keys.guest, token)
  assert result == CONTINUATION


def test_a_guest_continuation_expires_without_invitation_leeway(token_keys: TokenKeys) -> None:
  now = datetime.now(UTC)
  token = sign_guest_session(
    token_keys.guest,
    CONTINUATION,
    issued_at=now - timedelta(minutes=1),
    expires_at=now - timedelta(seconds=1),
  )

  result = verify_guest_session(token_keys.guest, token)
  assert result is Rejection.expired


def test_invitation_and_continuation_audiences_are_distinct(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  invitation = sign_guest(token_keys.guest, LINK, SHORTLIST)
  continuation = sign_claims(token_keys.guest, continuation_claims())
  # Each real token is missing claims required by the other verifier.
  invitation_as_session = verify_guest_session(token_keys.guest, invitation)
  session_as_invitation = verifier.reviewer(continuation)
  assert isinstance(invitation_as_session, Rejection)
  assert isinstance(session_as_invitation, Rejection)

  guest_with_continuation_audience = sign_claims(
    token_keys.guest, guest_claims(aud="talentflow-guest-session")
  )
  continuation_with_guest_audience = sign_claims(
    token_keys.guest, continuation_claims(aud="talentflow-guest")
  )
  invite_result = verifier.reviewer(guest_with_continuation_audience)
  continuation_result = verify_guest_session(token_keys.guest, continuation_with_guest_audience)

  assert invite_result is Rejection.wrong_audience
  assert continuation_result is Rejection.wrong_audience


def test_a_guest_continuation_requires_the_local_guest_key(token_keys: TokenKeys) -> None:
  token = sign_claims(token_keys.recruiter, continuation_claims())

  result = verify_guest_session(token_keys.guest, token)
  assert result is Rejection.unknown_key


@pytest.mark.parametrize(
  "override",
  [
    pytest.param({"purpose": "invitation"}, id="purpose"),
    pytest.param({"sid": "too-short"}, id="short-handle"),
    pytest.param({"sid": "s" * 42 + "+"}, id="handle-alphabet"),
    pytest.param({"iss": "elsewhere"}, id="issuer"),
    pytest.param({"tenant_id": "pod_alpha"}, id="tenant"),
    pytest.param({"shortlist_id": "cand_one"}, id="publication"),
    pytest.param({"clearance": 3}, id="extra-claim"),
  ],
)
def test_guest_continuation_claims_of_the_wrong_shape_are_refused(
  token_keys: TokenKeys, override: dict[str, object]
) -> None:
  token = sign_claims(token_keys.guest, continuation_claims(**override))

  result = verify_guest_session(token_keys.guest, token)
  assert result is Rejection.bad_claims


@pytest.mark.parametrize(
  "missing", ["iss", "aud", "iat", "exp", "purpose", "tenant_id", "shortlist_id", "sid"]
)
def test_a_guest_continuation_missing_a_required_claim_is_refused(
  token_keys: TokenKeys, missing: str
) -> None:
  claims = continuation_claims()
  del claims[missing]
  token = sign_claims(token_keys.guest, claims)

  result = verify_guest_session(token_keys.guest, token)
  assert result is Rejection.bad_claims


@pytest.mark.parametrize(
  ("issued_offset", "expires_offset", "rejection"),
  [
    pytest.param(0, 15 * 60 + 1, Rejection.bad_claims, id="over-cap"),
    pytest.param(60, 60, Rejection.bad_claims, id="zero-duration-future"),
    pytest.param(-1, -2, Rejection.expired, id="negative-duration-past"),
  ],
)
def test_a_guest_continuation_requires_a_valid_short_interval(
  token_keys: TokenKeys, issued_offset: int, expires_offset: int, rejection: Rejection
) -> None:
  now = int(time.time())
  claims = continuation_claims(iat=now + issued_offset, exp=now + expires_offset)
  token = sign_claims(token_keys.guest, claims)

  result = verify_guest_session(token_keys.guest, token)
  assert result is rejection


def test_a_guest_token_is_refused_as_a_recruiter_token(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_guest(token_keys.guest, LINK, SHORTLIST)

  assert verifier.recruiter(token) is Rejection.unknown_key


def test_a_recruiter_token_is_refused_as_a_guest_token(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))

  assert verifier.reviewer(token) is Rejection.unknown_key


def test_the_guest_key_cannot_mint_a_recruiter_token(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_claims(token_keys.guest, recruiter_claims())

  assert verifier.recruiter(token) is Rejection.unknown_key


def test_the_right_key_with_the_other_audience_is_wrong_audience(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_claims(token_keys.recruiter, recruiter_claims(aud="talentflow-guest"))

  assert verifier.recruiter(token) is Rejection.wrong_audience


def test_a_guest_token_living_past_72_hours_is_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  now = int(time.time())
  exactly = sign_claims(token_keys.guest, guest_claims(iat=now, exp=now + 72 * HOUR))
  longer = sign_claims(token_keys.guest, guest_claims(iat=now, exp=now + 72 * HOUR + 1))

  assert isinstance(verifier.reviewer(exactly), Reviewer)
  assert verifier.reviewer(longer) is Rejection.too_long_lived


def test_issuing_a_guest_token_past_72_hours_raises(token_keys: TokenKeys) -> None:
  with pytest.raises(ValueError):
    sign_guest(token_keys.guest, LINK, SHORTLIST, lifetime=timedelta(hours=72, seconds=1))


def test_a_guest_token_issued_in_the_future_is_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  now = int(time.time())
  token = sign_claims(token_keys.guest, guest_claims(iat=now + HOUR, exp=now + 2 * HOUR))

  assert verifier.reviewer(token) is Rejection.bad_claims


def test_an_expired_token_is_refused(verifier: JwtTokenVerifier, token_keys: TokenKeys) -> None:
  past = timedelta(minutes=-2)
  recruiter = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=past)
  guest = sign_guest(token_keys.guest, LINK, SHORTLIST, lifetime=past)

  assert verifier.recruiter(recruiter) is Rejection.expired
  assert verifier.reviewer(guest) is Rejection.expired


@pytest.mark.parametrize(
  "override",
  [
    {"tenant_id": "silico"},
    {"tenant_id": "pod_alpha"},
    {"pod_ids": ["ten_silico"]},
    {"pod_ids": "pod_alpha"},
    {"clearance": 0},
    {"clearance": 4},
    {"clearance": "2"},
    {"clearance": True},
    {"shortlist_id": "shl_demo"},
    {"iss": "elsewhere"},
    {"sub": "ten_silico"},
    {"sub": "act_"},
    {"sub": 7},
  ],
)
def test_recruiter_claims_of_the_wrong_shape_are_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys, override: dict[str, object]
) -> None:
  token = sign_claims(token_keys.recruiter, recruiter_claims(**override))

  assert verifier.recruiter(token) is Rejection.bad_claims


@pytest.mark.parametrize(
  "override",
  [{"jti": "shl_demo"}, {"shortlist_id": "cand_one"}, {"tenant_id": 1}, {"clearance": 3}],
)
def test_guest_claims_of_the_wrong_shape_are_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys, override: dict[str, object]
) -> None:
  token = sign_claims(token_keys.guest, guest_claims(**override))

  assert verifier.reviewer(token) is Rejection.bad_claims


@pytest.mark.parametrize("missing", ["jti", "shortlist_id", "tenant_id", "exp", "iat", "iss"])
def test_a_guest_token_missing_a_claim_is_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys, missing: str
) -> None:
  claims = guest_claims()
  del claims[missing]
  token = sign_claims(token_keys.guest, claims)

  assert verifier.reviewer(token) is Rejection.bad_claims


@pytest.mark.parametrize("missing", ["sub", "tenant_id", "pod_ids", "clearance", "exp", "iat"])
def test_a_recruiter_token_missing_a_claim_is_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys, missing: str
) -> None:
  claims = recruiter_claims()
  del claims[missing]
  token = sign_claims(token_keys.recruiter, claims)

  assert verifier.recruiter(token) is Rejection.bad_claims


@pytest.mark.parametrize("token", ["", "not.a.jwt", "a.b"])
def test_garbage_is_malformed(verifier: JwtTokenVerifier, token: str) -> None:
  assert verifier.recruiter(token) is Rejection.malformed
  assert verifier.reviewer(token) is Rejection.malformed


@pytest.mark.parametrize(
  "header",
  [{"alg": "EdDSA", "kid": 5}, {"alg": "EdDSA", "kid": "any", "crit": ["unknown"]}],
  ids=["kid_not_a_string", "unknown_critical_extension"],
)
def test_a_header_pyjwt_refuses_to_parse_is_malformed(
  verifier: JwtTokenVerifier, header: Mapping[str, object]
) -> None:
  token = f"{segment(header)}.{segment(recruiter_claims())}.c2ln"

  assert verifier.recruiter(token) is Rejection.malformed
  assert verifier.reviewer(token) is Rejection.malformed


def test_an_unsigned_token_is_refused(verifier: JwtTokenVerifier, token_keys: TokenKeys) -> None:
  header = {"alg": "none", "typ": "JWT", "kid": token_keys.recruiter.kid}
  token = f"{segment(header)}.{segment(recruiter_claims())}."

  assert verifier.recruiter(token) is Rejection.bad_signature


def test_an_hmac_token_keyed_with_the_public_key_is_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  public = base64.urlsafe_b64decode(token_keys.recruiter.x + "=")
  token = jwt.encode(
    recruiter_claims(), public, algorithm="HS256", headers={"kid": token_keys.recruiter.kid}
  )

  assert verifier.recruiter(token) is Rejection.bad_signature


def test_a_tampered_token_is_refused(verifier: JwtTokenVerifier, token_keys: TokenKeys) -> None:
  header, _, signature = sign_claims(token_keys.recruiter, recruiter_claims()).split(".")
  token = f"{header}.{segment(recruiter_claims(clearance=3))}.{signature}"

  assert verifier.recruiter(token) is Rejection.bad_signature


def test_a_key_set_whose_kid_is_not_the_thumbprint_does_not_load() -> None:
  key = SigningKey().key_set().keys[0].model_dump() | {"kid": "edited"}

  with pytest.raises(ValidationError, match="thumbprint"):
    KeySet.model_validate({"keys": [key]})


def test_a_key_set_whose_key_is_not_32_bytes_does_not_load() -> None:
  key = SigningKey().key_set().keys[0].model_dump() | {"x": "AAAA"}

  with pytest.raises(ValidationError, match="32-byte"):
    KeySet.model_validate({"keys": [key]})
