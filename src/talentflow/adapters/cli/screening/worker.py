"""Run the Stage 04 worker under the poll scopes its command line names."""

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from talentflow.adapters.pdf import PdfRefusal, read_text_pages
from talentflow.core.screening.inference import Inference
from talentflow.core.screening.queue import JobQueue, Screened, TriageReason
from talentflow.core.screening.worker import ScreeningInput, ScreeningInputs, infer, run_once
from talentflow.core.telemetry import EventSink
from talentflow.core.tenancy import ClientPodId, ConfidentialityTier, RecruiterScope, TenantId
from talentflow.lib.redaction import Profile, Refused, redact

_POLL_SECONDS = 1.0
SCOPE_HELP = (
  "TENANT:PODS:CLEARANCE, such as ten_silico:pod_7p2m,pod_8v6n:2 or ten_carbon_bank::3;"
  " repeat for several"
)


def poll_scope(text: str) -> RecruiterScope:
  """One `--scope`: the Tenant, its comma-separated Client Pods (maybe none), the Clearance."""
  try:
    tenant, pods, clearance = text.split(":")
    return RecruiterScope(
      TenantId(tenant),
      frozenset(ClientPodId(pod) for pod in pods.split(",") if pod),
      ConfidentialityTier(int(clearance)),
    )
  except ValueError:
    raise argparse.ArgumentTypeError(f"expected TENANT:PODS:CLEARANCE, got {text!r}") from None


type InferenceRoute = Callable[[ConfidentialityTier], Inference]

_REFUSED = {
  PdfRefusal.unreadable: TriageReason.unreadable_pdf,
  PdfRefusal.hidden_text: TriageReason.hidden_text,
}


def screen_input(route: InferenceRoute, data: ScreeningInput) -> Screened:
  """Read the PDF's text layer, apply model Redaction, then infer and verify: the worker's whole
  path from CV to outcome, which `just eval` also runs."""
  pages = read_text_pages(data.pdf)
  if isinstance(pages, PdfRefusal):
    return _REFUSED[pages]

  safe = redact(pages, name=data.name, profile=Profile.model)
  if isinstance(safe, Refused):
    return TriageReason.model_input_refused
  return infer(route(data.tier), safe.pages, data.policy)


@dataclass(frozen=True)
class WorkerOptions:
  scopes: tuple[RecruiterScope, ...]
  once: bool


def worker_options(argv: Sequence[str]) -> WorkerOptions:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--scope", action="append", type=poll_scope, required=True, help=SCOPE_HELP)
  parser.add_argument("--once", action="store_true", help="poll each configured scope once")
  args = parser.parse_args(argv)
  scopes: list[RecruiterScope] = args.scope
  return WorkerOptions(tuple(dict.fromkeys(scopes)), args.once)


def run_worker(
  queue: JobQueue,
  inputs: ScreeningInputs,
  route: InferenceRoute,
  options: WorkerOptions,
  events: EventSink,
) -> int:
  """`route` picks the model for each Candidate's Confidentiality Tier."""
  process = partial(screen_input, route)
  try:
    while True:
      worked = False
      failed = False
      for scope in options.scopes:
        try:
          worked = run_once(queue, inputs, process, scope, events) or worked
        except Exception:
          print("Screening work could not finish. Pending leases can be retried.", file=sys.stderr)
          failed = True
      if options.once:
        return int(failed)
      if not worked or failed:
        time.sleep(_POLL_SECONDS)
  except KeyboardInterrupt:
    return 0
