"""Development tokens for the demo, signed with keys under `.keys/` (gitignored), made on first use.

  just token recruiter ten_silico --pod pod_alpha --pod pod_beta --clearance 2
  just token guest ten_silico shl_demo --hours 24
  just token keys recruiter     # the JWKS `just dev` passes as RECRUITER_TOKEN_KEYS

Each prints one line on stdout, so `TOKEN=$(just token ...)` works. Running it again reuses the
keys, so earlier tokens keep verifying. Signing goes through the adapter that verifies, so a dev
token cannot drift from what the app accepts.
"""

import argparse
import os
import secrets
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
  Encoding,
  NoEncryption,
  PrivateFormat,
  load_pem_private_key,
)

from talentflow.adapters.identity.tokens import SigningKey, sign_guest, sign_recruiter
from talentflow.core.identity import GUEST_REVIEW_LINK_LIFETIME_MAX, GuestReviewLinkId
from talentflow.core.tenancy import (
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  TenantId,
)

KEYS = Path(__file__).parents[1] / ".keys"
KINDS = ("recruiter", "guest")
RECRUITER_LIFETIME = timedelta(hours=8)


def signing_key(keys: Path, kind: str) -> SigningKey:
  """`<keys>/<kind>.pem`, created readable by the owner only if it is missing."""
  path = keys / f"{kind}.pem"
  if not path.exists():
    keys.mkdir(mode=0o700, exist_ok=True)
    pem = Ed25519PrivateKey.generate().private_bytes(
      Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
      file.write(pem)
  private = load_pem_private_key(path.read_bytes(), password=None)
  if not isinstance(private, Ed25519PrivateKey):
    sys.exit(f"{path} is not an Ed25519 private key; delete it to make a new one")
  return SigningKey(private)


def recruiter_token(keys: Path, tenant: str, pods: Sequence[str], clearance: int) -> str:
  scope = RecruiterScope(
    tenant=TenantId(tenant),
    pods=frozenset(ClientPodId(pod) for pod in pods),
    clearance=ConfidentialityTier(clearance),
  )
  return sign_recruiter(signing_key(keys, "recruiter"), scope, lifetime=RECRUITER_LIFETIME)


def guest_token(keys: Path, tenant: str, shortlist: str, hours: float) -> str:
  """A fresh `grl_` link id each call. Sharing never recorded it, so it cannot be revoked."""
  link = GuestReviewLinkId(f"grl_{secrets.token_hex(8)}")
  scope = ShortlistScope(tenant=TenantId(tenant), shortlist=ShortlistId(shortlist))
  return sign_guest(signing_key(keys, "guest"), link, scope, lifetime=timedelta(hours=hours))


def parser() -> argparse.ArgumentParser:
  root = argparse.ArgumentParser(prog="just token", description="Sign a development token.")
  kinds = root.add_subparsers(dest="command", required=True)

  recruiter = kinds.add_parser("recruiter", help="a recruiter token, valid for 8 hours")
  recruiter.add_argument("tenant", help="a Tenant id, such as ten_silico")
  recruiter.add_argument(
    "--pod", action="append", default=[], help="a Client Pod id; repeat for several"
  )
  recruiter.add_argument("--clearance", type=int, choices=[1, 2, 3], default=1)

  guest = kinds.add_parser("guest", help="a guest token for one Shortlist")
  guest.add_argument("tenant", help="a Tenant id, such as ten_silico")
  guest.add_argument("shortlist", help="a Shortlist id, such as shl_demo")
  guest.add_argument(
    "--hours", type=float, default=GUEST_REVIEW_LINK_LIFETIME_MAX / timedelta(hours=1)
  )

  key_set = kinds.add_parser("keys", help="the JWKS that verifies one kind's tokens")
  key_set.add_argument("kind", choices=KINDS)
  return root


def main(argv: Sequence[str] | None = None, *, keys: Path = KEYS) -> None:
  cli = parser()
  args = cli.parse_args(argv)
  try:
    match args.command:
      case "recruiter":
        print(recruiter_token(keys, args.tenant, args.pod, args.clearance))
      case "guest":
        print(guest_token(keys, args.tenant, args.shortlist, args.hours))
      case _:
        print(signing_key(keys, args.kind).key_set().model_dump_json())
  except ValueError as error:
    cli.error(str(error))


if __name__ == "__main__":
  main()
