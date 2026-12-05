"""Redaction: removing personal data from text before it leaves the core.

`redact` takes a CV's extracted text page by page and returns either the redacted pages with what
was replaced in them, or a refusal when personal data survives. Redaction is one-way: no result
holds an original value, and no marker-to-original map exists anywhere.
"""

from talentflow.lib.redaction.engine import redact
from talentflow.lib.redaction.model import (
  CandidateName,
  Finding,
  PiiType,
  Profile,
  Redacted,
  RedactionResult,
  Refused,
  Residual,
)

__all__ = [
  "CandidateName",
  "Finding",
  "PiiType",
  "Profile",
  "Redacted",
  "RedactionResult",
  "Refused",
  "Residual",
  "redact",
]
