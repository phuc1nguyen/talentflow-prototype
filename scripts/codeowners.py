"""Read .github/CODEOWNERS and say who owns a path.

The last matching rule wins, as on GitHub. Patterns are rooted at the repo when they start with
`/`; a trailing `/` matches everything under that directory; `*` stays within one path segment and
`**/` spans any number of them.
"""

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parents[1]
CODEOWNERS = ROOT / ".github" / "CODEOWNERS"


@dataclass(frozen=True)
class Rule:
  pattern: str
  matcher: re.Pattern[str]
  owners: frozenset[str]


def compile_pattern(pattern: str) -> re.Pattern[str]:
  body = pattern.strip("/")
  regex = ""
  i = 0
  while i < len(body):
    if body.startswith("**/", i):
      regex += "(?:.*/)?"
      i += 3
    elif body.startswith("**", i):
      regex += ".*"
      i += 2
    elif body[i] == "*":
      regex += "[^/]*"
      i += 1
    else:
      regex += re.escape(body[i])
      i += 1
  prefix = "" if pattern.startswith("/") else "(?:.*/)?"
  suffix = "/.*" if pattern.endswith("/") else "(?:/.*)?"
  return re.compile(prefix + regex + suffix)


def parse(text: str) -> list[Rule]:
  rules: list[Rule] = []
  for line in text.splitlines():
    fields = line.split()
    if not fields or fields[0].startswith("#"):
      continue
    owners = frozenset(owner.removeprefix("@").lower() for owner in fields[1:])
    rules.append(Rule(fields[0], compile_pattern(fields[0]), owners))
  return rules


def read(path: Path = CODEOWNERS) -> list[Rule]:
  return parse(path.read_text())


def owners_of(rules: list[Rule], path: str) -> frozenset[str]:
  owners: frozenset[str] = frozenset()
  for rule in rules:
    if rule.matcher.fullmatch(path.lstrip("/")):
      owners = rule.owners
  return owners


def everyone(rules: list[Rule]) -> frozenset[str]:
  return frozenset[str]().union(*(rule.owners for rule in rules))
