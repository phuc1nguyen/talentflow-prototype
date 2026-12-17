"""A deterministic, in-process model that quotes each criterion's literal span."""

from talentflow.core.screening.inference import (
  LOCAL,
  EvaluationPolicy,
  Evidence,
  Reply,
  Scored,
  locate,
)

MODEL = "deterministic-mock-v1"


class DeterministicInference:
  """Quote each criterion's span from the first page that contains it, where any run of
  whitespace matches any other, as Evidence verification reads a quote."""

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    matched: list[Evidence] = []
    for criterion in policy.criteria:
      for number, page in enumerate(pages, 1):
        if locate(criterion.span, page) is not None:
          matched.append(Evidence(criterion.key, number, criterion.span))
          break
    return Reply(Scored(tuple(matched), MODEL), LOCAL)
