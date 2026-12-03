"""Check that every code owner of a changed path, other than the author, approved the pull request.

GitHub's own code-owner review accepts any one listed owner, so a change to the shared kernel or
to a joint file would pass with the author's partner silent. This check asks every owner. It runs
from the base branch, so a pull request cannot change the rules it is judged by.
"""

import json
import os
import sys
import urllib.request
from collections.abc import Iterable
from typing import Any

from codeowners import Rule, owners_of, read

API = "https://api.github.com"
COUNTED_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


def latest_states(reviews: Iterable[tuple[str, str]]) -> dict[str, str]:
  """Each reviewer's latest review state, ignoring comments, as GitHub counts them."""
  states: dict[str, str] = {}
  for login, state in reviews:
    if state in COUNTED_STATES:
      states[login.lower()] = state
  return states


def missing_approvals(
  rules: list[Rule], paths: Iterable[str], author: str, reviews: Iterable[tuple[str, str]]
) -> dict[str, list[str]]:
  """Each owner whose approval is missing, with the changed paths they own."""
  approved = {login for login, state in latest_states(reviews).items() if state == "APPROVED"}
  missing: dict[str, list[str]] = {}
  for path in sorted(set(paths)):
    for owner in sorted(owners_of(rules, path)):
      if owner != author.lower() and owner not in approved:
        missing.setdefault(owner, []).append(path)
  return missing


def get_pages(path: str, token: str) -> list[Any]:
  items: list[Any] = []
  page = 1
  while True:
    request = urllib.request.Request(
      f"{API}{path}?per_page=100&page={page}",
      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
      batch: list[Any] = json.load(response)
    items.extend(batch)
    if len(batch) < 100:
      return items
    page += 1


def main() -> None:
  token = os.environ["GH_TOKEN"]
  pull = f"/repos/{os.environ['REPO']}/pulls/{os.environ['PR_NUMBER']}"
  author = os.environ["PR_AUTHOR"]
  files = get_pages(f"{pull}/files", token)
  paths = [f["filename"] for f in files] + [
    f["previous_filename"] for f in files if f.get("previous_filename")
  ]
  reviews = [(r["user"]["login"], r["state"]) for r in get_pages(f"{pull}/reviews", token)]

  missing = missing_approvals(read(), paths, author, reviews)
  for owner, owned in missing.items():
    print(f"::error::Waiting for @{owner} to approve: {', '.join(owned)}")
  if not missing:
    print("Every code owner other than the author has approved.")
  sys.exit(1 if missing else 0)


if __name__ == "__main__":
  main()
