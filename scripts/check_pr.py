"""Check what a pull request's squash commit on main is made of.

The title becomes the subject, and the branch's commits are listed as the body, so each commit is
one line. Commit messages arrive on stdin separated by NUL bytes (`git log --format=%B%x00`).
"""

import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).parents[1]
PACKAGE = ROOT / "src" / "talentflow"
TYPES = ("feat", "fix", "refactor", "perf", "test", "docs", "build", "ci", "chore", "revert")
REPO_SCOPES = frozenset({"adapters", "repo"})
TITLE = re.compile(r"(?P<type>\w+)\((?P<scope>[\w-]+)\)!?: (?P<subject>\S.*)")
ATTRIBUTION = re.compile(r"co-authored-by:|generated with \[?claude", re.IGNORECASE)


def module_scopes(package: Path = PACKAGE) -> frozenset[str]:
  return frozenset(
    module.parent.name
    for container in ("core", "lib")
    for module in (package / container).glob("*/__init__.py")
  )


def problems(title: str, commit_messages: Sequence[str], scopes: frozenset[str]) -> list[str]:
  found: list[str] = []
  allowed = ", ".join(sorted(scopes | REPO_SCOPES))
  match = TITLE.fullmatch(title)
  if match is None:
    found.append(f"Title must be `type(scope): subject`, with a scope from: {allowed}.")
  else:
    if match["type"] not in TYPES:
      found.append(f"Type `{match['type']}` must be one of: {', '.join(TYPES)}.")
    if match["scope"] not in scopes | REPO_SCOPES:
      found.append(
        f"Scope `{match['scope']}` must be the module the change is in, one of: {allowed}."
      )
    if match["subject"].endswith("."):
      found.append("Subject must not end with a period.")
  for message in commit_messages:
    subject, _, body = message.strip().partition("\n")
    if body.strip():
      found.append(
        f"Commit `{subject}` has a body. Keep each commit to one line; put detail in the PR."
      )
  if any(ATTRIBUTION.search(message) for message in commit_messages):
    found.append("Commit messages must not carry a Co-Authored-By or Generated-with line.")
  return found


def split_messages(log: str) -> list[str]:
  return [message for message in log.split("\0") if message.strip()]


def main() -> None:
  found = problems(os.environ["PR_TITLE"], split_messages(sys.stdin.read()), module_scopes())
  for problem in found:
    print(f"::error::{problem}")
  sys.exit(1 if found else 0)


if __name__ == "__main__":
  main()
