"""One real OpenRouter call on a synthetic sample CV, run only when `OPENROUTER_API_KEY` is set.

Each run spends from the demo key, so run it by hand a few times, never in a loop. It prints the
latency, cost and serving provider that ADR 0006 records.
"""

import os

import pytest

from talentflow.adapters.http.intake.samples import SAMPLES
from talentflow.adapters.inference.screening.openrouter import OpenRouterInference
from talentflow.adapters.pdf import read_text_pages
from talentflow.core.screening.inference import (
  Criterion,
  Evaluation,
  EvaluationPolicy,
  Inferred,
  ModelProvider,
)
from talentflow.core.screening.worker import infer
from talentflow.lib.redaction import Profile, Refused, redact

KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = "deepseek/deepseek-v4.1-flash-1017"
POLICY = EvaluationPolicy(
  "bp02-criteria-v1",
  (
    Criterion("sql", 25, "SQL joins for case reconciliation"),
    Criterion("queue", 35, "Hàng đợi bất đồng bộ / async job queue"),
    Criterion("audit", 25, "Đối soát nhật ký / audit trail reconciliation"),
    Criterion("continuity", 15, "Disaster-recovery rehearsal"),
  ),
)


@pytest.mark.skipif(KEY is None, reason="OPENROUTER_API_KEY is not set")
def test_a_real_model_evaluates_a_sample_cv() -> None:
  assert KEY is not None
  sample = SAMPLES["fixture-s04-si-high-cv.pdf"]
  pages = read_text_pages(sample.content())
  assert isinstance(pages, tuple)
  safe = redact(pages, name=sample.name.for_redaction(), profile=Profile.model)
  assert not isinstance(safe, Refused)

  result = infer(OpenRouterInference(KEY, MODEL, spend_limit_usd=0.05), safe.pages, POLICY)

  assert isinstance(result, Inferred)
  usage = result.usage
  print(
    f"\nlatency_ms={result.latency_ms:.0f} token_cost_usd={usage.token_cost_usd}"
    f" prompt_tokens={usage.prompt_tokens} completion_tokens={usage.completion_tokens}"
    f" provider={usage.provider} result={result.result!r}"
  )
  assert usage.provider not in {ModelProvider.local, ModelProvider.none}
  assert usage.token_cost_usd > 0
  assert isinstance(result.result, Evaluation)
