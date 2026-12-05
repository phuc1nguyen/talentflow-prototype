"""Composition root: the only place that wires concrete adapters to the core."""

import json
import sys

import uvicorn

from talentflow.adapters.http.app import create_app
from talentflow.adapters.http.auth import RefuseAllTokens
from talentflow.adapters.identity.tokens import JwtTokenVerifier, KeySet
from talentflow.config import Settings
from talentflow.core.identity import TokenVerifier


def token_verifier(settings: Settings) -> TokenVerifier:
  match settings.recruiter_token_keys, settings.guest_token_keys:
    case KeySet() as recruiter_keys, KeySet() as guest_keys:
      return JwtTokenVerifier(recruiter_keys=recruiter_keys, guest_keys=guest_keys)
    case _:
      return RefuseAllTokens()


def main() -> None:
  if "--dump-openapi" in sys.argv[1:]:
    print(json.dumps(create_app().openapi(), indent=2))
    return

  settings = Settings()
  uvicorn.run(create_app(tokens=token_verifier(settings)), host="0.0.0.0", port=settings.port)


if __name__ == "__main__":
  main()
