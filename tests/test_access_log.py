import io
import logging
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
import uvicorn
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send
from uvicorn.logging import AccessFormatter

from talentflow.adapters.http.access_log import redact_guest_tokens

TOKEN = "eyJhbGciOiJFZERTQSJ9.guest-review-link.c2lnbmF0dXJl"


@dataclass(frozen=True)
class Server:
  url: str
  log: io.StringIO


async def _not_found(scope: Scope, receive: Receive, send: Send) -> None:
  await PlainTextResponse("not found", status_code=404)(scope, receive, send)


@pytest.fixture
def server() -> Iterator[Server]:
  redact_guest_tokens()
  server = uvicorn.Server(uvicorn.Config(_not_found, host="127.0.0.1", port=0))
  log = io.StringIO()
  handler = logging.StreamHandler(log)
  handler.setFormatter(AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s'))
  access = logging.getLogger("uvicorn.access")
  access.addHandler(handler)
  thread = threading.Thread(target=server.run, daemon=True)
  thread.start()
  while not server.started:
    assert thread.is_alive(), "uvicorn stopped before it started"
    threading.Event().wait(0.05)
  yield Server(f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}", log)
  server.should_exit = True
  thread.join(timeout=10)
  access.removeHandler(handler)


def _get(url: str) -> None:
  with pytest.raises(urllib.error.HTTPError):
    urllib.request.urlopen(url, timeout=5)


def test_the_access_log_redacts_the_guest_token_but_keeps_other_paths(server: Server) -> None:
  _get(f"{server.url}/guest/sharing/{TOKEN}")
  _get(f"{server.url}/guest/scorecards/{TOKEN}")
  _get(f"{server.url}/sharing/?view=published")

  logged = server.log.getvalue()
  assert TOKEN not in logged
  assert '"GET /guest/sharing/[redacted] HTTP/1.1" 404' in logged
  assert '"GET /guest/scorecards/[redacted] HTTP/1.1" 404' in logged
  assert '"GET /sharing/?view=published HTTP/1.1" 404' in logged
