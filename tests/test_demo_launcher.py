"""The demo launcher stops the listener and the worker together."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

LAUNCHER = Path(__file__).parents[1] / "scripts" / "demo_launcher.py"
CHILD = """
import os, pathlib, signal, sys, time
if sys.argv[2] == "stubborn":
  signal.signal(signal.SIGINT, signal.SIG_IGN)
pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(float(sys.argv[3]))
sys.exit(3)
"""


def _child(pid_file: Path, kind: str = "polite", lifetime: float = 60) -> list[str]:
  return [sys.executable, "-c", CHILD, str(pid_file), kind, str(lifetime)]


def _launch(*children: list[str], grace: float = 5) -> subprocess.Popen[str]:
  driver = (
    f"import sys, demo_launcher; sys.exit(demo_launcher.supervise({children!r}, grace={grace}))"
  )
  return subprocess.Popen(
    [sys.executable, "-c", driver],
    env=os.environ | {"PYTHONPATH": str(LAUNCHER.parent)},
    stderr=subprocess.PIPE,
    text=True,
  )


def _pids(*pid_files: Path) -> list[int]:
  deadline = time.monotonic() + 10
  while not all(path.exists() and path.read_text() for path in pid_files):
    assert time.monotonic() < deadline, "children did not start"
    time.sleep(0.05)
  return [int(path.read_text()) for path in pid_files]


def _running(pid: int) -> bool:
  try:
    os.kill(pid, 0)
  except ProcessLookupError:
    return False
  return True


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_stop_signal_stops_both_children(tmp_path: Path, signum: signal.Signals) -> None:
  app, worker = tmp_path / "app", tmp_path / "worker"
  launcher = _launch(_child(app), _child(worker))
  pids = _pids(app, worker)
  launcher.send_signal(signum)
  assert launcher.wait(10) == 0
  assert not any(_running(pid) for pid in pids)


def test_child_that_ignores_the_stop_signal_is_killed_after_the_grace(tmp_path: Path) -> None:
  app, worker = tmp_path / "app", tmp_path / "worker"
  launcher = _launch(_child(app), _child(worker, "stubborn"), grace=0.5)
  pids = _pids(app, worker)
  launcher.send_signal(signal.SIGINT)
  assert launcher.wait(10) == 0
  assert not any(_running(pid) for pid in pids)


def test_one_child_exiting_stops_the_other_and_reports_failure(tmp_path: Path) -> None:
  app, worker = tmp_path / "app", tmp_path / "worker"
  launcher = _launch(_child(app), _child(worker, lifetime=0.5))
  pids = _pids(app, worker)
  assert launcher.wait(10) == 3
  assert not any(_running(pid) for pid in pids)
  assert launcher.stderr is not None
  assert "exited with 3; stopped the demo." in launcher.stderr.read()
