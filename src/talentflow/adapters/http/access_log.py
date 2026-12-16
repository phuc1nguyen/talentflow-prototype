"""Keeps Guest Review Link tokens out of uvicorn's access log."""

import logging
import re

GUEST_TOKEN = re.compile(r"/guest/sharing/[^/?\s]+")
REDACTED = "/guest/sharing/[redacted]"


class _RedactGuestTokens(logging.Filter):
  def filter(self, record: logging.LogRecord) -> bool:
    if isinstance(record.args, tuple):
      record.args = tuple(
        GUEST_TOKEN.sub(REDACTED, arg) if isinstance(arg, str) else arg for arg in record.args
      )
    return True


_FILTER = _RedactGuestTokens()


def redact_guest_tokens() -> None:
  logging.getLogger("uvicorn.access").addFilter(_FILTER)
