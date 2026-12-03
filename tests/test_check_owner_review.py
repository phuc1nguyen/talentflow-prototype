import pytest
from check_owner_review import missing_approvals
from codeowners import owners_of, parse

RULES = parse(
  """
* @phuc1nguyen @Slavster
/src/talentflow/core/tenancy/ @phuc1nguyen @Slavster
/src/talentflow/core/screening/ @phuc1nguyen
/src/talentflow/adapters/**/sharing/ @Slavster
/tests/sharing/ @Slavster
"""
)


@pytest.mark.parametrize(
  ("path", "owners"),
  [
    ("README.md", {"phuc1nguyen", "slavster"}),
    ("src/talentflow/core/screening/model.py", {"phuc1nguyen"}),
    ("src/talentflow/core/screening_extra.py", {"phuc1nguyen", "slavster"}),
    ("src/talentflow/adapters/sharing/routes.py", {"slavster"}),
    ("src/talentflow/adapters/postgres/sharing/tables.py", {"slavster"}),
    ("src/talentflow/adapters/postgres/sharing_tables.py", {"phuc1nguyen", "slavster"}),
    ("tests/sharing/test_links.py", {"slavster"}),
  ],
)
def test_the_last_matching_rule_owns_a_path(path: str, owners: set[str]) -> None:
  assert owners_of(RULES, path) == owners


def test_an_author_merges_a_change_only_they_own_without_review() -> None:
  paths = ["src/talentflow/core/screening/model.py"]

  assert missing_approvals(RULES, paths, "phuc1nguyen", []) == {}


def test_a_change_in_the_other_owners_module_waits_for_them() -> None:
  paths = ["src/talentflow/adapters/postgres/sharing/tables.py"]

  assert missing_approvals(RULES, paths, "phuc1nguyen", []) == {"slavster": paths}


def test_a_joint_change_needs_the_owner_who_is_not_the_author() -> None:
  paths = ["src/talentflow/core/tenancy/model.py"]

  assert missing_approvals(RULES, paths, "Slavster", []) == {"phuc1nguyen": paths}
  assert missing_approvals(RULES, paths, "Slavster", [("phuc1nguyen", "APPROVED")]) == {}


def test_only_a_reviewers_latest_decision_counts() -> None:
  paths = ["README.md"]
  reviews = [("Slavster", "APPROVED"), ("Slavster", "COMMENTED"), ("Slavster", "CHANGES_REQUESTED")]

  assert missing_approvals(RULES, paths, "phuc1nguyen", reviews) == {"slavster": paths}
  assert missing_approvals(RULES, paths, "phuc1nguyen", [*reviews, ("Slavster", "APPROVED")]) == {}
