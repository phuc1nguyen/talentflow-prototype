import pytest
from check_pr import module_scopes, problems, split_messages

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
  assert problems(title, [], SCOPES) == []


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
  [problem] = problems(title, [], SCOPES)

  assert complaint in problem


@pytest.mark.parametrize(
  "message",
  [
    "docs: add the guide\n\nCo-Authored-By: Someone <someone@example.com>",
    "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
  ],
)
def test_an_attribution_line_in_a_commit_message_fails(message: str) -> None:
  found = problems("docs(repo): add the guide", [message], SCOPES)

  assert any("Co-Authored-By" in problem for problem in found)


def test_one_line_commits_pass() -> None:
  messages = ["feat(redaction): mark phones\n", "test(redaction): cover landlines\n"]

  assert problems("feat(redaction): mark phones", messages, SCOPES) == []


def test_a_commit_with_a_body_fails_and_names_the_commit() -> None:
  messages = ["feat(redaction): mark phones\n", "fix(redaction): keep zeros\n\nCCCD keeps it.\n"]

  [problem] = problems("feat(redaction): mark phones", messages, SCOPES)

  assert "`fix(redaction): keep zeros` has a body" in problem


def test_the_log_splits_on_nul_bytes() -> None:
  log = "feat(redaction): mark phones\n\0fix(redaction): keep zeros\n\nCCCD keeps it.\n\0\n"

  assert split_messages(log) == [
    "feat(redaction): mark phones\n",
    "fix(redaction): keep zeros\n\nCCCD keeps it.\n",
  ]


def test_scopes_come_from_the_core_and_lib_packages() -> None:
  assert {"identity", "tenancy", "intake", "screening", "sharing", "redaction"} <= module_scopes()
