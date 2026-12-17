"""Extract consented text-layer PDF pages for the native redaction callers."""

import logging
from enum import StrEnum
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PyPdfError


class PdfRefusal(StrEnum):
  unreadable = "unreadable"
  hidden_text = "hidden_text"


def read_text_pages(content: bytes) -> tuple[str, ...] | None:
  # Parser diagnostics may contain source material. Callers provide their own safe status.
  logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)
  try:
    pdf = PdfReader(BytesIO(content), strict=True)
    if pdf.is_encrypted:
      return None
    pages = tuple(page.extract_text() for page in pdf.pages)
  except PyPdfError, ValueError:
    return None
  return pages if any(page.strip() for page in pages) else None
