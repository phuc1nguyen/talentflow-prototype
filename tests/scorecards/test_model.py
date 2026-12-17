"""The Rubric, Rating and Panel rules that hold before anything is stored."""

from datetime import timedelta

import pytest

from talentflow.core.scorecards.model import (
  Criterion,
  Rating,
  Reason,
  Rubric,
  RubricId,
  check_new_panel,
  ratings_for,
)
from talentflow.core.tenancy import RequisitionId

ANCHORS = ("one", "two", "three", "four", "five")
RUBRIC = Rubric(
  RubricId("rub_demo"),
  1,
  RequisitionId("req_demo"),
  (Criterion("sql", "SQL", ANCHORS), Criterion("queues", "Queues", ANCHORS)),
)


def test_ratings_follow_the_rubric_order() -> None:
  sql, queues = Rating(4, Reason("joins")), Rating(2, Reason("retries"))

  assert ratings_for(RUBRIC, {"queues": queues, "sql": sql}) == (("sql", sql), ("queues", queues))


@pytest.mark.parametrize("keys", [("sql",), ("sql", "queues", "extra")], ids=["missing", "extra"])
def test_ratings_must_cover_exactly_the_rubric(keys: tuple[str, ...]) -> None:
  with pytest.raises(ValueError, match="every criterion"):
    ratings_for(RUBRIC, {key: Rating(3, Reason("why")) for key in keys})


@pytest.mark.parametrize("value", [0, 6])
def test_a_rating_is_one_to_five(value: int) -> None:
  with pytest.raises(ValueError, match="1 to 5"):
    Rating(value, Reason("why"))


def test_a_reason_is_stripped_and_required() -> None:
  assert Reason("  clear evidence \n").text == "clear evidence"
  for text in ("   ", "x" * 1001):
    with pytest.raises(ValueError, match="reason"):
      Reason(text)


def test_a_rubric_needs_distinct_criteria() -> None:
  with pytest.raises(ValueError, match="unique"):
    Rubric(RubricId("rub_demo"), 1, RequisitionId("req_demo"), (RUBRIC.criteria[0],) * 2)
  with pytest.raises(ValueError, match="five written anchors"):
    Criterion("sql", "SQL", ("one", "two", "", "four", "five"))


@pytest.mark.parametrize(
  ("labels", "lifetime"),
  [
    ((), timedelta(hours=1)),
    (("Reviewer A", " Reviewer A "), timedelta(hours=1)),
    (("Reviewer A",), timedelta(hours=72, seconds=1)),
    (("Reviewer A",), timedelta(0)),
  ],
  ids=["no reviewer", "repeated label", "over 72 h", "no lifetime"],
)
def test_a_new_panel_needs_distinct_reviewers_and_a_grant_of_at_most_72_hours(
  labels: tuple[str, ...], lifetime: timedelta
) -> None:
  with pytest.raises(ValueError):
    check_new_panel(labels, lifetime)
