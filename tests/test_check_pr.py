import pytest
from check_pr import module_scopes, problems

SCOPES = frozenset({"screening", "sharing", "redaction"})


@pytest.mark.parametrize(
  "title",
  [
    "feat(screening): score a screening run",
    "fix(redaction)!: mark each phone number apart",
    "chore(repo): bump uv",
    "refactor(adapters): split the HTTP routes",
  ],
)
def test_a_conventional_title_with_a_known_scope_passes(title: str) -> None:
  assert problems(title, "", SCOPES) == []


@pytest.mark.parametrize(
  ("title", "complaint"),
  [
    ("feat: score a screening run", "Title must be"),
    ("Score a screening run", "Title must be"),
    ("feature(screening): score a screening run", "Type `feature`"),
    ("feat(scoring): score a screening run", "Scope `scoring`"),
    ("feat(screening): score a screening run.", "period"),
  ],
)
def test_a_title_outside_the_convention_names_the_fix(title: str, complaint: str) -> None:
  [problem] = problems(title, "", SCOPES)

  assert complaint in problem


@pytest.mark.parametrize(
  "commit_messages",
  [
    "docs: add the guide\n\nCo-Authored-By: Someone <someone@example.com>",
    "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
  ],
)
def test_an_attribution_line_in_a_commit_message_fails(commit_messages: str) -> None:
  [problem] = problems("docs(repo): add the guide", commit_messages, SCOPES)

  assert "Co-Authored-By" in problem


def test_scopes_come_from_the_core_and_lib_packages() -> None:
  assert {"identity", "tenancy", "intake", "screening", "sharing", "redaction"} <= module_scopes()
