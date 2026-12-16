"""The synthetic sample CVs Intake lists, by file name: the only files the app serves.

Each sample carries the name parts its PDF prints, so Redaction removes the name before the model
reads the CV. `outcome` is what the deterministic mock gives under the `bp02-criteria-v1`
Requisitions `just seed-demo` inserts: a Band, or `triage` for a CV that goes to manual triage.
"""

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from talentflow.core.intake.model import CandidateName

FOLDER = Path(__file__).with_name("sample_cvs")
FITS = "Case systems specialist"

type Outcome = Literal["strong", "partial", "insufficient", "triage"]


@dataclass(frozen=True)
class SampleCv:
  filename: str
  label: str
  demonstrates: str
  pages: int
  outcome: Outcome
  name: CandidateName
  fits: str = FITS

  def content(self) -> bytes:
    return (FOLDER / self.filename).read_bytes()


_NAME = CandidateName("Đắc", "Vân", "Lam")

SAMPLES = MappingProxyType(
  {
    sample.filename: sample
    for sample in (
      SampleCv(
        "fixture-s04-si-high-cv.pdf",
        "Sample A",
        "Three of four criteria, quoted from pages 1 to 3; the audit line sits past the first"
        " 4,096 characters, so it counts only because every page is read.",
        4,
        "strong",
        _NAME,
      ),
      SampleCv(
        "fixture-s04-si-changed-cv.pdf",
        "Sample B",
        "The async job queue skill moved to page 4 and still counts.",
        4,
        "partial",
        _NAME,
      ),
      SampleCv(
        "fixture-s04-si-mid-cv.pdf",
        "Sample C",
        "Two criteria matched; the audit line is gone.",
        4,
        "partial",
        _NAME,
      ),
      SampleCv(
        "fixture-s04-si-low-cv.pdf",
        "Sample D",
        "One criterion matched, so a Disposition needs a written rationale.",
        4,
        "insufficient",
        _NAME,
      ),
      SampleCv(
        "fixture-s04-model-refused-cv.pdf",
        "Sample E",
        "The name runs into an email address, so Redaction refuses the CV before any model"
        " reads it.",
        1,
        "triage",
        _NAME,
      ),
    )
  }
)
