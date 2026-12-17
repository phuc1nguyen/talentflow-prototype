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
  JwtTokenVerifier,
  KeySet,
  SigningKey,
  sign_admin,
  sign_claims,
  sign_guest,
  sign_recruiter,
  sign_scorecard_guest,
)
from talentflow.core.identity import (
  Admin,
  GuestReviewLinkId,
  PanelReviewer,
  Recruiter,
  Rejection,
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

SCOPE = RecruiterScope(
  tenant=TenantId("ten_silico"),
  pods=frozenset({ClientPodId("pod_alpha"), ClientPodId("pod_beta")}),
  clearance=ConfidentialityTier.restricted,
)
RECRUITER = Recruiter(ActorId("act_2c7hn5q8"), SCOPE)
ADMIN = Admin(ActorId("act_8s3vn6q1"), AdminScope(TenantId("ten_silico")))
SHORTLIST = ShortlistScope(tenant=TenantId("ten_silico"), shortlist=ShortlistId("shl_demo"))
LINK = GuestReviewLinkId("grl_demo")
ASSIGNMENT = AssignmentScope(tenant=TenantId("ten_silico"), assignment=AssignmentId("asg_demo"))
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


def admin_claims(**override: object) -> dict[str, object]:
  now = int(time.time())
  return {
    "iss": "talentflow",
    "aud": "talentflow-admin",
    "iat": now,
    "exp": now + HOUR,
    "sub": "act_8s3vn6q1",
    "tenant_id": "ten_silico",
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


def segment(data: Mapping[str, object]) -> str:
  return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


@pytest.fixture
def verifier(token_keys: TokenKeys) -> JwtTokenVerifier:
  return token_keys.verifier()


def test_a_recruiter_token_yields_its_actor_and_scope(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))

  assert verifier.recruiter(token) == RECRUITER


def test_an_admin_token_yields_its_actor_and_tenant(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_admin(token_keys.admin, ADMIN, lifetime=timedelta(hours=1))

  assert verifier.admin(token) == ADMIN


def test_each_kind_refuses_the_admin_token_and_the_admin_kind_refuses_the_others(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  admin = sign_admin(token_keys.admin, ADMIN, lifetime=timedelta(hours=1))
  recruiter = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))
  guest = sign_guest(token_keys.guest, LINK, SHORTLIST)

  assert verifier.recruiter(admin) is verifier.reviewer(admin) is Rejection.unknown_key
  assert verifier.admin(recruiter) is verifier.admin(guest) is Rejection.unknown_key


def test_one_key_for_both_kinds_still_refuses_the_other_audience(token_keys: TokenKeys) -> None:
  shared = token_keys.recruiter.key_set()
  verifier = JwtTokenVerifier(recruiter_keys=shared, guest_keys=shared, admin_keys=shared)
  admin = sign_admin(token_keys.recruiter, ADMIN, lifetime=timedelta(hours=1))
  recruiter = sign_recruiter(token_keys.recruiter, RECRUITER, lifetime=timedelta(hours=1))

  assert verifier.admin(admin) == ADMIN
  assert verifier.admin(recruiter) is Rejection.wrong_audience
  assert isinstance(verifier.recruiter(admin), Rejection)


@pytest.mark.parametrize(
  "override",
  [
    {"tenant_id": "pod_alpha"},
    {"sub": "ten_silico"},
    {"pod_ids": []},
    {"clearance": 3},
    {"role": "admin"},
    {"iss": "elsewhere"},
  ],
)
def test_admin_claims_of_the_wrong_shape_are_refused(
  verifier: JwtTokenVerifier, token_keys: TokenKeys, override: dict[str, object]
) -> None:
  token = sign_claims(token_keys.admin, admin_claims(**override))

  assert verifier.admin(token) is Rejection.bad_claims


def test_a_guest_token_yields_its_reviewer(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_guest(token_keys.guest, LINK, SHORTLIST, lifetime=timedelta(hours=24))

  reviewer = verifier.reviewer(token)

  assert isinstance(reviewer, ShortlistReviewer)
  assert (reviewer.link, reviewer.scope) == (LINK, SHORTLIST)
  assert abs(reviewer.expires_at - (datetime.now(UTC) + timedelta(hours=24))) < timedelta(seconds=5)


def test_a_scorecard_token_yields_a_panel_reviewer_for_its_one_assignment(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  token = sign_scorecard_guest(token_keys.guest, ASSIGNMENT, lifetime=timedelta(hours=24))

  reviewer = verifier.reviewer(token)

  assert isinstance(reviewer, PanelReviewer)
  assert reviewer.scope == ASSIGNMENT
  assert abs(reviewer.expires_at - (datetime.now(UTC) + timedelta(hours=24))) < timedelta(seconds=5)


@pytest.mark.parametrize(
  "claims",
  [
    guest_claims(assignment_id="asg_demo"),
    guest_claims(jti="asg_demo", shortlist_id="shl_demo", assignment_id="asg_demo"),
    {key: value for key, value in guest_claims().items() if key != "shortlist_id"},
    guest_claims(jti="asg_other", assignment_id="asg_demo", shortlist_id=None),
    guest_claims(jti="grl_demo", assignment_id="grl_demo", shortlist_id=None),
  ],
  ids=["both_scopes", "both_scopes_assignment_jti", "no_scope", "jti_not_the_grant", "bad_id"],
)
def test_a_guest_token_carries_exactly_one_scope(
  verifier: JwtTokenVerifier, token_keys: TokenKeys, claims: dict[str, object]
) -> None:
  claims = {key: value for key, value in claims.items() if value is not None}

  assert verifier.reviewer(sign_claims(token_keys.guest, claims)) is Rejection.bad_claims


def test_issuing_a_scorecard_token_past_72_hours_raises(token_keys: TokenKeys) -> None:
  with pytest.raises(ValueError):
    sign_scorecard_guest(token_keys.guest, ASSIGNMENT, lifetime=timedelta(hours=72, seconds=1))


def test_a_guest_invitation_uses_supplied_issuance_time(
  verifier: JwtTokenVerifier, token_keys: TokenKeys
) -> None:
  issued_at = datetime.now(UTC).replace(microsecond=250_000) - timedelta(hours=1)
  token = sign_guest(
    token_keys.guest, LINK, SHORTLIST, lifetime=timedelta(hours=24), issued_at=issued_at
  )
  reviewer = verifier.reviewer(token)

  assert isinstance(reviewer, ShortlistReviewer)
  assert reviewer.expires_at == issued_at.replace(microsecond=0) + timedelta(hours=24)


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

  assert isinstance(verifier.reviewer(exactly), ShortlistReviewer)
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
