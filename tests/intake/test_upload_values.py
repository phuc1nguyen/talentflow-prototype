from datetime import UTC, datetime, timedelta, timezone

import pytest

from talentflow.core.intake.model import MAX_CV_BYTES, CandidateName, CvUpload
from talentflow.core.tenancy import ConfidentialityTier


def test_name_retains_nfc_parts_and_derives_vietnamese_accent_free_names() -> None:
  name = CandidateName("Đa\u0323̆ng", "Ngọc Hà", "đức").for_redaction()

  assert (name.family, name.middle, name.given) == ("Đặng", "Ngọc Hà", "đức")
  assert (name.family_accent_free, name.middle_accent_free, name.given_accent_free) == (
    "Dang",
    "Ngoc Ha",
    "duc",
  )


@pytest.mark.parametrize("family", ["", "  ", "Example2", "example@example.invalid", "Example\x00"])
def test_family_name_requires_name_characters(family: str) -> None:
  with pytest.raises(ValueError):
    CandidateName(family, None, "Example")


@pytest.mark.parametrize(
  "filename", ["../sample.pdf", r"C:\sample.pdf", r"dir\sample.pdf", "x.txt"]
)
def test_upload_rejects_unusable_filename(filename: str) -> None:
  with pytest.raises(ValueError):
    CvUpload(
      CandidateName("Example", None, "Sample"),
      filename,
      b"%PDF-1.4",
      ConfidentialityTier.standard,
      datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_upload_normalizes_recorded_consent_to_utc() -> None:
  upload = CvUpload(
    CandidateName("Family", None, "Sample"),
    "fixture.pdf",
    b"%PDF-1.4",
    ConfidentialityTier.standard,
    datetime(2026, 12, 1, 16, tzinfo=timezone(timedelta(hours=7))),
  )

  assert upload.consent_at.isoformat() == "2026-12-01T09:00:00+00:00"


@pytest.mark.parametrize("content", [b"not a PDF", b"%PDF-" + b"0" * MAX_CV_BYTES])
def test_upload_requires_a_bounded_pdf_envelope(content: bytes) -> None:
  with pytest.raises(ValueError):
    CvUpload(
      CandidateName("Family", None, "Sample"),
      "fixture.pdf",
      content,
      ConfidentialityTier.standard,
      datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_upload_rejects_a_consent_time_outside_the_utc_year_range() -> None:
  with pytest.raises(ValueError, match="timestamp range"):
    CvUpload(
      CandidateName("Family", None, "Sample"),
      "fixture.pdf",
      b"%PDF-1.4",
      ConfidentialityTier.standard,
      datetime.fromisoformat("0001-01-01T00:00:00+01:00"),
    )
