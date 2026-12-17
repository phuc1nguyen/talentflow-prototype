"""`just token`: synthetic tokens that the verifier accepts with the keys `just dev` exports."""

import stat
from pathlib import Path

import dev_token
import pytest

from talentflow.adapters.identity.tokens import JwtTokenVerifier, KeySet
from talentflow.core.identity import Admin, Recruiter, ShortlistReviewer
from talentflow.core.tenancy import (
  ActorId,
  AdminScope,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ShortlistId,
  TenantId,
)


def run(capsys: pytest.CaptureFixture[str], keys: Path, *argv: str) -> str:
  dev_token.main(argv, keys=keys)
  return capsys.readouterr().out.strip()


def verifier(capsys: pytest.CaptureFixture[str], keys: Path) -> JwtTokenVerifier:
  return JwtTokenVerifier(
    recruiter_keys=KeySet.model_validate_json(run(capsys, keys, "keys", "recruiter")),
    guest_keys=KeySet.model_validate_json(run(capsys, keys, "keys", "guest")),
    admin_keys=KeySet.model_validate_json(run(capsys, keys, "keys", "admin")),
  )


def test_a_dev_recruiter_token_verifies_against_the_exported_keys(
  capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
  argv = ("recruiter", "ten_silico", "--actor", "act_2c7hn5q8", "--pod", "pod_alpha")
  token = run(capsys, tmp_path, *argv, "--pod", "pod_beta", "--clearance", "2")

  assert verifier(capsys, tmp_path).recruiter(token) == Recruiter(
    actor=ActorId("act_2c7hn5q8"),
    scope=RecruiterScope(
      tenant=TenantId("ten_silico"),
      pods=frozenset({ClientPodId("pod_alpha"), ClientPodId("pod_beta")}),
      clearance=ConfidentialityTier.restricted,
    ),
  )


def test_a_dev_admin_token_verifies_against_the_exported_keys(
  capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
  token = run(capsys, tmp_path, "admin", "ten_silico", "--actor", "act_8s3vn6q1")

  assert verifier(capsys, tmp_path).admin(token) == Admin(
    ActorId("act_8s3vn6q1"), AdminScope(TenantId("ten_silico"))
  )


def test_a_dev_guest_token_verifies_against_the_exported_keys(
  capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
  token = run(capsys, tmp_path, "guest", "ten_silico", "shl_demo", "--hours", "24")

  reviewer = verifier(capsys, tmp_path).reviewer(token)

  assert isinstance(reviewer, ShortlistReviewer)
  assert reviewer.scope.shortlist == ShortlistId("shl_demo")


def test_the_keys_are_reused_and_private_to_their_owner(
  capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
  first = run(capsys, tmp_path, "keys", "recruiter")
  second = run(capsys, tmp_path, "keys", "recruiter")

  assert first == second
  assert stat.S_IMODE((tmp_path / "recruiter.pem").stat().st_mode) == 0o600


@pytest.mark.parametrize(
  "argv",
  [
    ("recruiter", "silico", "--actor", "act_2c7hn5q8"),
    ("recruiter", "ten_silico", "--actor", "ten_silico"),
    ("recruiter", "ten_silico"),
    ("guest", "ten_silico", "shl_demo", "--hours", "73"),
  ],
  ids=["not_a_tenant_id", "not_an_actor_id", "no_actor", "past_72_hours"],
)
def test_a_token_the_verifier_would_refuse_is_never_printed(
  capsys: pytest.CaptureFixture[str], tmp_path: Path, argv: tuple[str, ...]
) -> None:
  with pytest.raises(SystemExit) as exited:
    dev_token.main(argv, keys=tmp_path)

  assert exited.value.code == 2
  assert capsys.readouterr().out == ""
