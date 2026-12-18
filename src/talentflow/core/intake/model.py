"""Validated values for CV admission."""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PureWindowsPath

from talentflow.core.tenancy import ConfidentialityTier, RequisitionId
from talentflow.lib.redaction import CandidateName as RedactionName

MAX_CV_BYTES = 10 * 1024 * 1024
_OPERATION_KEY = re.compile(r"[0-9a-f]{32}")


def valid_operation_key(value: str) -> bool:
  return _OPERATION_KEY.fullmatch(value) is not None


def _name_part(value: str, *, required: bool) -> str:
  if any(unicodedata.category(char).startswith("C") for char in value):
    raise ValueError("CandidateName parts must contain only name characters")
  normalized = unicodedata.normalize("NFC", " ".join(value.split()))
  if not normalized and not required:
    return ""
  if (
    len(normalized) > 100
    or not any(char.isalpha() for char in normalized)
    or any(
      not (unicodedata.category(char)[0] in "LM" or char in " -'\u2019") for char in normalized
    )
  ):
    raise ValueError("CandidateName parts must contain only name characters")
  return normalized


def _accent_free(part: str) -> str:
  translated = part.translate(str.maketrans("đĐ", "dD"))
  return "".join(
    char
    for char in unicodedata.normalize("NFD", translated)
    if not unicodedata.category(char).startswith("M")
  )


@dataclass(frozen=True)
class CandidateName:
  family: str
  middle: str | None
  given: str

  def __post_init__(self) -> None:
    object.__setattr__(self, "family", _name_part(self.family, required=True))
    object.__setattr__(self, "middle", _name_part(self.middle or "", required=False) or None)
    object.__setattr__(self, "given", _name_part(self.given, required=True))

  def for_redaction(self) -> RedactionName:
    middle = self.middle or ""
    return RedactionName(
      self.family,
      middle,
      self.given,
      _accent_free(self.family),
      _accent_free(middle),
      _accent_free(self.given),
    )


@dataclass(frozen=True)
class CvUpload:
  name: CandidateName
  filename: str
  content: bytes
  tier: ConfidentialityTier
  consent_at: datetime
  # True when the server stamped `consent_at` as the request arrived. The receipt then matches a
  # retry on everything else and keeps the first instant, so a second click replays the job.
  consent_stamped: bool = False

  def __post_init__(self) -> None:
    if (
      not 4 < len(self.filename) <= 255
      or self.filename != self.filename.strip()
      or "/" in self.filename
      or PureWindowsPath(self.filename).name != self.filename
      or any(unicodedata.category(char).startswith("C") for char in self.filename)
      or not self.filename.lower().endswith(".pdf")
    ):
      raise ValueError("The upload needs a plain PDF filename")
    if len(self.content) > MAX_CV_BYTES or not self.content.startswith(b"%PDF-"):
      raise ValueError("The upload needs PDF bytes within the size limit")
    if self.consent_at.utcoffset() is None:
      raise ValueError("Recorded consent needs a timestamp with a UTC offset")
    try:
      consent_at = self.consent_at.astimezone(UTC)
    except OverflowError:
      raise ValueError("Recorded consent falls outside the timestamp range") from None
    object.__setattr__(self, "consent_at", consent_at)


@dataclass(frozen=True)
class RequisitionChoice:
  id: RequisitionId
  title: str


class IntakeFailure(StrEnum):
  unavailable = "unavailable"
  conflict = "conflict"


class ModelChoice(StrEnum):
  """Which model Intake asks Screening to score a CV with."""

  mock = "mock"
  real = "real"


@dataclass(frozen=True)
class RealModelRequest:
  """A Recruiter's request to score a Sample CV with the real model. Intake grants it below
  Confidentiality Tier 3 while the real-model allowance has a run left today for `visitor`, a
  keyed hash of the client address, and for all visitors together."""

  visitor: str = field(repr=False)
  per_visitor: int
  total: int
