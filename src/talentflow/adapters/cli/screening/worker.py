"""Run the local Stage 04 worker under explicit synthetic poll scopes."""

import argparse
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from talentflow.adapters.identity.course import CARBON_BANK, OTHER_POD, REFERENCE_POD, SILICO
from talentflow.core.screening.inference import InvalidEvaluationInput, evaluate
from talentflow.core.screening.queue import JobOutcome, JobQueue, TriageReason
from talentflow.core.screening.worker import ScreeningInput, ScreeningInputs, run_once
from talentflow.core.tenancy import ConfidentialityTier, RecruiterScope
from talentflow.lib.redaction import Profile, Refused, redact

_POLL_SECONDS = 1.0
_POLL_SCOPES = {
  "silico-reference": RecruiterScope(
    SILICO, frozenset({REFERENCE_POD}), ConfidentialityTier.restricted
  ),
  "silico-other": RecruiterScope(SILICO, frozenset({OTHER_POD}), ConfidentialityTier.restricted),
  "carbon-bank-tier2": RecruiterScope(CARBON_BANK, frozenset(), ConfidentialityTier.restricted),
  "carbon-bank": RecruiterScope(CARBON_BANK, frozenset(), ConfidentialityTier.exec_band_l9),
}


def _process(data: ScreeningInput) -> JobOutcome:
  """A small, text-layer-only PDF adapter for the queue runner."""
  try:
    pdf = PdfReader(BytesIO(data.pdf), strict=True)
    if pdf.is_encrypted:
      return TriageReason.unreadable_pdf
    pages = tuple(page.extract_text() for page in pdf.pages)
  except PyPdfError, ValueError:
    return TriageReason.unreadable_pdf
  if not any(page.strip() for page in pages):
    return TriageReason.unreadable_pdf

  safe = redact(pages, name=data.name, profile=Profile.model)
  if isinstance(safe, Refused):
    return TriageReason.model_input_refused
  try:
    return evaluate(safe.pages, data.policy)
  except InvalidEvaluationInput:
    return TriageReason.invalid_model_input


@dataclass(frozen=True)
class WorkerOptions:
  scopes: tuple[RecruiterScope, ...]
  once: bool


def worker_options(argv: Sequence[str]) -> WorkerOptions:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--scope", action="append", choices=_POLL_SCOPES, required=True)
  parser.add_argument("--once", action="store_true", help="poll each configured scope once")
  args = parser.parse_args(argv)
  scope_names: list[str] = args.scope
  return WorkerOptions(tuple(_POLL_SCOPES[name] for name in dict.fromkeys(scope_names)), args.once)


def run_worker(queue: JobQueue, inputs: ScreeningInputs, options: WorkerOptions) -> int:
  # Parser diagnostics can contain input. The worker reports only stable status reasons.
  logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)
  try:
    while True:
      worked = False
      failed = False
      for scope in options.scopes:
        try:
          worked = run_once(queue, inputs, _process, scope) or worked
        except Exception:
          print("Screening work could not finish. Pending leases can be retried.", file=sys.stderr)
          failed = True
      if options.once:
        return int(failed)
      if not worked or failed:
        time.sleep(_POLL_SECONDS)
  except KeyboardInterrupt:
    return 0
