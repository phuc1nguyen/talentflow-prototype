"""Redaction over synthetic CV text. Every name, number and address here is invented."""

import unicodedata
from dataclasses import replace

import pytest

from talentflow.lib.redaction import (
  CandidateName,
  Finding,
  PiiType,
  Profile,
  Redacted,
  Refused,
  Residual,
  redact,
)

AN = CandidateName(
  family="Nguyễn",
  middle="Văn",
  given="An",
  family_accent_free="Nguyen",
  middle_accent_free="Van",
  given_accent_free="An",
)


def redacted(*pages: str, profile: Profile = Profile.model) -> Redacted:
  result = redact(pages, name=AN, profile=profile)
  assert isinstance(result, Redacted), result
  return result


def test_text_without_personal_data_comes_back_unchanged() -> None:
  result = redacted("Built a payments ledger in Go.", "Skills: Python, SQL")

  assert result.pages == ("Built a payments ledger in Go.", "Skills: Python, SQL")
  assert result.findings == ()


def test_an_email_becomes_a_numbered_marker_with_a_finding() -> None:
  result = redacted("Contact: an.dev@example.com")

  assert result.pages == ("Contact: [PII_EMAIL_01]",)
  assert result.findings == (Finding(PiiType.email, 1, "[PII_EMAIL_01]"),)


def test_the_same_value_keeps_its_marker_across_pages_and_another_value_gets_the_next() -> None:
  result = redacted("Email an.dev@example.com or an.home@example.org", "Again: AN.DEV@example.com")

  assert result.pages == ("Email [PII_EMAIL_01] or [PII_EMAIL_02]", "Again: [PII_EMAIL_01]")
  assert result.findings == (
    Finding(PiiType.email, 1, "[PII_EMAIL_01]"),
    Finding(PiiType.email, 1, "[PII_EMAIL_02]"),
    Finding(PiiType.email, 2, "[PII_EMAIL_01]"),
  )


@pytest.mark.parametrize(
  "phone", ["0912345678", "0912 345 678", "0912.345.678", "0912-345-678", "+84 912 345 678"]
)
def test_a_vietnamese_phone_number_in_common_spellings_is_caught(phone: str) -> None:
  assert redacted(f"Phone: {phone}.").pages == ("Phone: [PII_PHONE_01].",)


def test_a_phone_written_with_and_without_the_country_code_is_one_value() -> None:
  result = redacted("Call +84912345678 or 0912 345 678; home +84 28 3000 1111")

  assert result.pages == ("Call [PII_PHONE_01] or [PII_PHONE_01]; home [PII_PHONE_02]",)


@pytest.mark.parametrize(
  ("text", "expected"),
  [
    ("CCCD: 001099012345", "CCCD: [PII_CCCD_01]"),
    ("Số CCCD 079199000111 cấp tại Hà Nội", "Số CCCD [PII_CCCD_01] cấp tại Hà Nội"),
    ("CMND: 012345678", "CMND: [PII_CMND_01]"),
    ("Passport No. C1234567", "Passport No. [PII_PASSPORT_01]"),
  ],
)
def test_identity_document_numbers_are_caught_by_their_format(text: str, expected: str) -> None:
  assert redacted(text).pages == (expected,)


def test_numbers_of_other_lengths_are_not_identity_documents() -> None:
  text = "Cut costs by 1234567890123 VND across 12345678 rows in 2019-2023"

  assert redacted(text).pages == (text,)


def test_profile_links_are_caught_and_the_same_profile_keeps_its_marker() -> None:
  result = redacted(
    "github.com/an-dev-test · https://www.linkedin.com/in/an-dev-test/",
    "Code: https://github.com/an-dev-test",
  )

  assert result.pages == ("[PII_GITHUB_01] · [PII_LINKEDIN_01]", "Code: [PII_GITHUB_01]")


@pytest.mark.parametrize(
  "written", ["Nguyễn Văn An", "NGUYEN VAN AN", "An Nguyen", "nguyễn an", "Văn An"]
)
def test_the_candidates_name_is_caught_in_any_order_case_and_accenting(written: str) -> None:
  result = redacted(f"CV of {written}, backend engineer")

  assert result.pages == ("CV of [PII_NAME_01], backend engineer",)


def test_every_spelling_of_the_candidates_name_shares_one_marker() -> None:
  decomposed = unicodedata.normalize("NFD", "Nguyễn Văn An")

  result = redacted(f"{decomposed}\nAn Nguyen led an team")

  assert result.pages == ("[PII_NAME_01]\n[PII_NAME_01] led an team",)


@pytest.mark.parametrize(
  ("line", "expected"),
  [
    ("Address: 12 Test Lane, Ward 9, Hue", "Address: [PII_ADDRESS_01]"),
    ("Địa chỉ: 34 Phố Thử, Quận Mẫu", "Địa chỉ: [PII_ADDRESS_01]"),
    ("Religion: Example Faith", "Religion: [PII_RELIGION_01]"),
    ("Tôn giáo: Không", "Tôn giáo: [PII_RELIGION_01]"),
    ("Marital status: Single", "Marital status: [PII_MARITAL_STATUS_01]"),
    ("Tình trạng hôn nhân: Độc thân", "Tình trạng hôn nhân: [PII_MARITAL_STATUS_01]"),
    ("Hometown: Sample Province", "Hometown: [PII_HOMETOWN_01]"),
    ("Quê quán: Tỉnh Mẫu", "Quê quán: [PII_HOMETOWN_01]"),
    ("Health: Mild asthma", "Health: [PII_HEALTH_01]"),
    ("Sức khỏe: Tốt", "Sức khỏe: [PII_HEALTH_01]"),
    ("Ethnicity: Sample Group", "Ethnicity: [PII_ETHNICITY_01]"),
    ("Dân tộc: Kinh", "Dân tộc: [PII_ETHNICITY_01]"),
    ("Expected salary: 40,000,000 VND", "Expected salary: [PII_SALARY_01]"),
    ("Mức lương mong muốn: 35 triệu", "Mức lương mong muốn: [PII_SALARY_01]"),
    ("Date of birth: 01/02/1999", "Date of birth: [PII_DATE_OF_BIRTH_01]"),
    ("Ngày sinh: 1999-02-01", "Ngày sinh: [PII_DATE_OF_BIRTH_01]"),
    ("DOB 1.2.1999", "DOB [PII_DATE_OF_BIRTH_01]"),
    ("Mã số thuế: 0100000001", "Mã số thuế: [PII_TAX_ID_01]"),
    ("Tax ID: 0100000001-001", "Tax ID: [PII_TAX_ID_01]"),
    ("Bank account: 0000 1111 2222", "Bank account: [PII_BANK_ACCOUNT_01]"),
    ("STK: 19000000000001", "STK: [PII_BANK_ACCOUNT_01]"),
  ],
)
def test_a_labeled_field_loses_its_value_and_keeps_its_label(line: str, expected: str) -> None:
  assert redacted(f"{line}\nSkills: Go").pages == (f"{expected}\nSkills: Go",)


def test_dates_without_a_birth_label_stay() -> None:
  text = "Backend engineer, 01/02/2019 - 03/04/2023"

  assert redacted(text).pages == (text,)


def test_a_health_check_section_becomes_one_marker_up_to_the_next_section() -> None:
  page = (
    "Appendix: pre-employment health check\n"
    "Height 170 cm, weight 60 kg\n"
    "Blood pressure 120/80, eyesight 10/10\n"
    "Skills\n"
    "Go, SQL"
  )

  assert redacted("Backend engineer", page).pages == (
    "Backend engineer",
    "[PII_HEALTH_01]\nSkills\nGo, SQL",
  )


def test_a_vietnamese_health_check_page_is_redacted_whole() -> None:
  page = "Kết quả khám sức khỏe\nChiều cao 160 cm\nPhân loại sức khỏe: Loại I"

  assert redacted(page).pages == ("[PII_HEALTH_01]",)


@pytest.mark.parametrize(
  ("text", "expected"),
  [
    (
      "Backend engineer. I am hard of hearing and use captions; chat suits me. Go, SQL.",
      "Backend engineer. [PII_HEALTH_01] Go, SQL.",
    ),
    ("• Tôi là người khuyết tật vận động, đi xe lăn", "• [PII_HEALTH_01]"),
  ],
)
def test_a_sentence_naming_a_disability_is_redacted_whole(text: str, expected: str) -> None:
  assert redacted(text).pages == (expected,)


@pytest.mark.parametrize(
  "text",
  [
    "• Ran the annual health check campaign for 500 staff.",
    "• Disabled the legacy feature flags after the migration.",
    "• Designed blind scorecards for a double-blind review.",
  ],
)
def test_work_that_mentions_health_words_stays(text: str) -> None:
  assert redacted(text).pages == (text,)


WORK_HISTORY = (
  "Summary: six years in payments, most recently at Lotus Pay Labs.\n"
  "WORK EXPERIENCE\n"
  "Lotus Pay Labs | Backend Engineer | 2020 - 2024\n"
  "Developer at Blue Heron Soft (2017 - 2020)",
  "Kinh nghiệm làm việc\n"
  "Công ty: Công ty Mẫu Thử\n"
  "EDUCATION\n"
  "Sample University of Technology, 2013 - 2017\n"
  "Referee: a manager at blue heron soft",
)


def test_guest_also_removes_the_employers_named_in_the_work_history_everywhere() -> None:
  result = redacted(*WORK_HISTORY, profile=Profile.guest)

  assert result.pages == (
    "Summary: six years in payments, most recently at [PII_EMPLOYER_01].\n"
    "WORK EXPERIENCE\n"
    "[PII_EMPLOYER_01] | Backend Engineer | 2020 - 2024\n"
    "Developer at [PII_EMPLOYER_02] (2017 - 2020)",
    "Kinh nghiệm làm việc\n"
    "Công ty: [PII_EMPLOYER_03]\n"
    "EDUCATION\n"
    "Sample University of Technology, 2013 - 2017\n"
    "Referee: a manager at [PII_EMPLOYER_02]",
  )


def test_model_keeps_employer_names() -> None:
  assert redacted(*WORK_HISTORY, profile=Profile.model).pages == WORK_HISTORY


@pytest.mark.parametrize("profile", list(Profile))
def test_personal_data_left_after_redacting_refuses_the_cv(profile: Profile) -> None:
  # Text extraction glued the name to the email: the name is replaced, the email's tail is not.
  result = redact(["Nguyen Van An.nguyen@example.com"], name=AN, profile=profile)

  assert result == Refused(residuals=(Residual(PiiType.email, 1),))


CV = (
  "NGUYỄN VĂN AN\n"
  "Email: an.dev@example.com · Phone: +84 912 345 678\n"
  "Address: 12 Test Lane, Hue (call 0912345678 first)\n"
  "Date of birth: 01/02/1999 · CCCD: 001099012345\n"
  "github.com/an-dev-test\n"
  "WORK EXPERIENCE\n"
  "Lotus Pay Labs | Backend Engineer | 2020 - 2024",
  "Expected salary: 40,000,000 VND\nReligion: Example Faith\nReferee: An Nguyen's manager",
)
ORIGINALS = (
  "NGUYỄN",
  "Nguyen",
  "an.dev",
  "912",
  "Test Lane",
  "1999",
  "001099012345",
  "an-dev-test",
  "40,000,000",
  "Example Faith",
  "Lotus",
)


@pytest.mark.parametrize("profile", list(Profile))
def test_no_original_value_survives_anywhere_in_the_result(profile: Profile) -> None:
  result = redacted(*CV, profile=profile)

  survivors = [value for value in ORIGINALS if value in repr(result)]
  assert survivors == ([] if profile is Profile.guest else ["Lotus"])


@pytest.mark.parametrize("missing", ["family", "given", "family_accent_free", "given_accent_free"])
def test_a_name_needs_its_family_and_given_parts(missing: str) -> None:
  with pytest.raises(ValueError, match="family and given"):
    replace(AN, **{missing: " "})
