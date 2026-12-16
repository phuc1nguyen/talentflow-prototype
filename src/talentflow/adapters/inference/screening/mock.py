"""A deterministic, in-process model that quotes each criterion's literal span."""

from unicodedata import normalize

from talentflow.core.screening.inference import EvaluationPolicy, Evidence, Scored

MODEL = "deterministic-mock-v1"


class DeterministicInference:
  """Quote each criterion's span from the first NFC page that contains it."""

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Scored:
    normalized = tuple(normalize("NFC", page) for page in pages)
    matched: list[Evidence] = []
    points = 0
    for criterion in policy.criteria:
      for number, page in enumerate(normalized, 1):
        if criterion.span in page:
          matched.append(Evidence(criterion.key, number, criterion.span))
          points += criterion.points
          break
    total = sum(criterion.points for criterion in policy.criteria)
    return Scored(points / total, tuple(matched), MODEL)
