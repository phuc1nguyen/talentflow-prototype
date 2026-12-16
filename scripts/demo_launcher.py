"""Run the local course listener and the Stage 04 worker together, and stop both together.

Both children inherit this process's environment, so they share one synthetic database profile.
Ctrl-C or SIGTERM, or either child exiting, stops the other child and then this launcher.
"""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from types import FrameType

WORKER_SCOPES = ("silico-reference", "silico-other", "carbon-bank-tier2", "carbon-bank")
GRACE_SECONDS = 10.0
_TICK_SECONDS = 0.2


def demo_commands(python: str = sys.executable) -> tuple[list[str], list[str]]:
  listener = [python, "-m", "talentflow"]
  worker = [*listener, "--worker", *(arg for scope in WORKER_SCOPES for arg in ("--scope", scope))]
  return listener, worker


def supervise(commands: Sequence[Sequence[str]], *, grace: float = GRACE_SECONDS) -> int:
  """Return 0 after a stop signal, or the first child's failure code if a child exits first."""
  stopping: list[int] = []

  def stop(signum: int, _frame: FrameType | None) -> None:
    stopping.append(signum)

  for signum in (signal.SIGINT, signal.SIGTERM):
    signal.signal(signum, stop)

  # Each child leads its own session, so a terminal Ctrl-C reaches only this launcher, which
  # then stops every child the same way whether the signal came from a terminal or `kill`.
  children: list[tuple[subprocess.Popen[bytes], Sequence[str]]] = []
  exited = None
  try:
    for command in commands:
      if stopping:
        break
      children.append((subprocess.Popen(command, start_new_session=True), command))
    while not stopping and exited is None:
      time.sleep(_TICK_SECONDS)
      exited = next((child for child in children if child[0].poll() is not None), None)
  finally:
    _stop_all([child for child, _ in children], grace)

  if exited is None:
    return 0
  child, command = exited
  code = child.returncode
  print(f"{' '.join(command)} exited with {code}; stopped the demo.", file=sys.stderr)
  return code if code > 0 else 1


def _stop_all(children: Sequence[subprocess.Popen[bytes]], grace: float) -> None:
  for child in children:
    _signal_group(child, signal.SIGINT)
  deadline = time.monotonic() + grace
  for child in children:
    try:
      child.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
      _signal_group(child, signal.SIGKILL)
      child.wait()


def _signal_group(child: subprocess.Popen[bytes], signum: signal.Signals) -> None:
  if child.poll() is None:
    with suppress(ProcessLookupError):
      os.killpg(child.pid, signum)


if __name__ == "__main__":
  sys.exit(supervise(demo_commands()))
