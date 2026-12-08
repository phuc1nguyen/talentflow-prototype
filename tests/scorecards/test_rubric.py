"""The form accepts anchored ratings and short, nonempty reasons."""

import pytest

from talentflow.core import scorecards


def test_each_rubric_answer_needs_a_rating_and_reason() -> None:
  answer = scorecards.RubricAnswer(5, "  Described a corroborating check.  ")
  assert answer.rating == 5
  assert answer.reason == "Described a corroborating check."

  for rating, reason in ((0, "Example"), (6, "Example"), (3, "   "), (3, "x" * 501)):
    with pytest.raises(ValueError):
      scorecards.RubricAnswer(rating, reason)
