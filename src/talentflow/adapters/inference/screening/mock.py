"""A deterministic, in-process model that quotes each criterion's literal span."""

from unicodedata import normalize

from talentflow.core.screening.inference import LOCAL, EvaluationPolicy, Evidence, Reply, Scored

MODEL = "deterministic-mock-v1"


class DeterministicInference:
  """Quote each criterion's span from the first NFC page that contains it."""

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    normalized = tuple(normalize("NFC", page) for page in pages)
    matched: list[Evidence] = []
    for criterion in policy.criteria:
      for number, page in enumerate(normalized, 1):
        if criterion.span in page:
          matched.append(Evidence(criterion.key, number, criterion.span))
          break
    return Reply(Scored(tuple(matched), MODEL), LOCAL)
