"""Relative Markdown links resolve to files, and their anchors to headings, in the checkout."""

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).parents[1]
FENCE = re.compile(r"^(```|~~~).*?^\1", re.MULTILINE | re.DOTALL)
INLINE_CODE = re.compile(r"`[^`\n]*`")
INLINE_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
REFERENCE_LINK = re.compile(r"^\s*\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)", re.MULTILINE)
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
EXTERNAL = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def markdown_files() -> list[Path]:
  listed = subprocess.run(
    ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "*.md"],
    cwd=ROOT,
    capture_output=True,
    check=True,
    text=True,
  ).stdout
  return sorted(path for name in listed.split("\0") if name and (path := ROOT / name).is_file())


def prose(path: Path) -> str:
  return INLINE_CODE.sub("", FENCE.sub("", path.read_text(encoding="utf-8")))


def anchors(path: Path) -> set[str]:
  return {
    re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
    for heading in HEADING.findall(prose(path))
  }


def broken_links(path: Path) -> list[str]:
  text = prose(path)
  broken: list[str] = []
  for target in INLINE_LINK.findall(text) + REFERENCE_LINK.findall(text):
    if EXTERNAL.match(target):
      continue
    location, _, fragment = target.partition("#")
    resolved = (path.parent / unquote(location)).resolve() if location else path
    if not resolved.exists():
      broken.append(f"{target} (no such path)")
    elif fragment and resolved.suffix == ".md" and fragment.lower() not in anchors(resolved):
      broken.append(f"{target} (no such heading)")
  return broken


def test_every_relative_markdown_link_resolves() -> None:
  broken = {
    str(path.relative_to(ROOT)): links for path in markdown_files() if (links := broken_links(path))
  }
  assert broken == {}
