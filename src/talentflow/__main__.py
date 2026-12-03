"""Composition root: the only place that wires concrete adapters to the core."""

import json
import sys

import uvicorn

from talentflow.adapters.http.app import create_app
from talentflow.config import Settings


def main() -> None:
  if "--dump-openapi" in sys.argv[1:]:
    print(json.dumps(create_app().openapi(), indent=2))
    return

  settings = Settings()
  uvicorn.run(create_app(), host="0.0.0.0", port=settings.port)


if __name__ == "__main__":
  main()
