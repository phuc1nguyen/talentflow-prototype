"""What redaction takes and returns. No type here can hold an original value."""

from dataclasses import dataclass
from enum import StrEnum


class Profile(StrEnum):
  """Which personal data a caller needs removed."""

  model = "model"
  """Everything personal. Runs before the AI model sees a CV."""
  guest = "guest"
  """Everything `model` removes plus employer names. Produces the anonymized CV for reviewers."""


class PiiType(StrEnum):
  """A kind of personal data. Its value, upper-cased, names the marker: `[PII_PHONE_01]`."""

  candidate_name = "name"
  cccd = "cccd"
  cmnd = "cmnd"
  passport = "passport"
  phone = "phone"
  email = "email"
  address = "address"
  date_of_birth = "date_of_birth"
  tax_id = "tax_id"
  bank_account = "bank_account"
  github = "github"
  linkedin = "linkedin"
  salary = "salary"
  marital_status = "marital_status"
  religion = "religion"
  hometown = "hometown"
  ethnicity = "ethnicity"
  health = "health"
  employer = "employer"


@dataclass(frozen=True)
class CandidateName:
  """The candidate's name as intake records it: each part, and the part without accents.

  A part may hold several words (a middle name such as `Thị Ngọc`) or none (an empty middle).
  """

  family: str
  middle: str
  given: str
  family_accent_free: str
  middle_accent_free: str
  given_accent_free: str

  def __post_init__(self) -> None:
    parts = (self.family, self.given, self.family_accent_free, self.given_accent_free)
    if not all(part.strip() for part in parts):
      raise ValueError(
        "A candidate's name needs its family and given parts, with and without accents"
      )


@dataclass(frozen=True)
class Finding:
  """One value redaction replaced: its type, the 1-based page, and the marker now in its place."""

  type: PiiType
  page: int
  marker: str


@dataclass(frozen=True)
class Residual:
  """Personal data still found in the redacted text: its type and 1-based page, never its value."""

  type: PiiType
  page: int


@dataclass(frozen=True)
class Redacted:
  """Pages safe for the profile asked for, and what was replaced in them."""

  pages: tuple[str, ...]
  findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Refused:
  """Redaction could not clear the CV. There are no pages to read: a `guest` CV is not shared,
  and a `model` input goes to manual triage instead of the AI model."""

  residuals: tuple[Residual, ...]


type RedactionResult = Redacted | Refused
