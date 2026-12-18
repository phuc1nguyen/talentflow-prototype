"""The redaction engine: detect, replace with numbered markers, then check the output again."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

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

type Detectors = Sequence[tuple[PiiType, re.Pattern[str]]]

# A labeled value never starts with a marker, so a redacted field is not found again.
FREE_TEXT = r"(?!\[PII_)\S(?:[^\n]*\S)?"
DATE = (
  r"(?:0?[1-9]|[12]\d|3[01])[/.-](?:0?[1-9]|1[0-2])[/.-](?:19|20)\d\d"
  r"|(?:19|20)\d\d-(?:0?[1-9]|1[0-2])-(?:0?[1-9]|[12]\d|3[01])"
)


def labeled(labels: str, value: str, *, colon: bool) -> re.Pattern[str]:
  """A field label, English or Vietnamese, then its value on the same line. The hit is the value.

  A value of free text runs to the end of the line, so its label needs a colon to tell it from
  prose; a value with a format of its own may follow the label directly.
  """
  separator = r"[^\S\n]*:[^\S\n]*" if colon else r"[^\S\n]*:?[^\S\n]*"
  return re.compile(rf"(?<!\w)(?:{labels}){separator}(?P<value>{value})", re.IGNORECASE)


WORK_HISTORY_HEADINGS = (
  r"(?:work |professional )?(?:experience|history)|employment(?: history)?"
  r"|kinh nghiệm(?: làm việc)?|quá trình công tác"
)
OTHER_HEADINGS = (
  r"education|skills|projects|certifications?|languages|references|activities|summary|objective"
  r"|học vấn|kỹ năng|dự án|chứng chỉ|ngoại ngữ|hoạt động|mục tiêu"
)
SECTIONS = f"{WORK_HISTORY_HEADINGS}|{OTHER_HEADINGS}"
WORK_HISTORY = re.compile(WORK_HISTORY_HEADINGS, re.IGNORECASE)
OTHER_SECTION = re.compile(OTHER_HEADINGS, re.IGNORECASE)
HEALTH_CHECK = (
  r"(?:kết quả |giấy )?khám sức kh(?:ỏe|oẻ)"
  r"|(?:pre-employment |annual )?(?:health check|medical (?:examination|check-?up|report))"
)
# A disability or condition named in prose; `disabled` is left out, it is everyday tech English.
CONDITION = (
  r"hard of hearing|deaf|hearing (?:impair\w*|loss|aids?)|visual(?:ly)? impair\w*|low vision"
  r"|wheelchair|disability|disabilities|chronic (?:illness|condition)"
  r"|khuyết tật|khiếm thính|khiếm thị|xe lăn|bệnh mãn tính"
)

# Checked in this order; on a tie for the same text, the earlier detector wins.
PATTERNS: Detectors = (
  (PiiType.email, re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
  (
    PiiType.github,
    re.compile(r"(?:https?://)?(?:www\.)?github\.com/[\w-]+/?", re.IGNORECASE),
  ),
  (
    PiiType.linkedin,
    re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[\w%-]+/?", re.IGNORECASE),
  ),
  # +84 or 0, then a mobile (3, 5, 7, 8 or 9 and eight digits) or a landline (2 and nine
  # digits), grouped by spaces, dots or dashes.
  (
    PiiType.phone,
    re.compile(r"(?<![\w+])(?:\+84[ .-]?|0)(?:[35789](?:[ .-]?\d){8}|2(?:[ .-]?\d){9})(?!\d)"),
  ),
  (
    PiiType.date_of_birth,
    labeled(
      r"date of birth|birth ?date|d\.?o\.?b\.?|born(?: on)?|ngày(?: tháng năm)? sinh|sinh ngày",
      DATE,
      colon=False,
    ),
  ),
  (
    PiiType.tax_id,
    labeled(r"tax (?:id|code|number)|mã số thuế|mst", r"\d{10}(?:-\d{3})?(?!\d)", colon=False),
  ),
  (
    PiiType.bank_account,
    labeled(
      r"bank account(?: number| no\.?)?|account (?:number|no\.?)|số tài khoản|stk",
      r"\d(?:[ .-]?\d){5,18}(?!\d)",
      colon=False,
    ),
  ),
  # 12 digits kept as text, so the leading zero of the province code (001 to 096) survives.
  (PiiType.cccd, re.compile(r"(?<!\d)0(?:0[1-9]|[1-8]\d|9[0-6])\d{9}(?!\d)")),
  (PiiType.cmnd, re.compile(r"(?<!\d)\d{9}(?!\d)")),
  # A Vietnamese passport: one capital letter and seven digits.
  (PiiType.passport, re.compile(r"\b[A-Z]\d{7}\b")),
  (PiiType.address, labeled(r"address|địa chỉ|dia chi", FREE_TEXT, colon=True)),
  (PiiType.religion, labeled(r"religion|tôn giáo", FREE_TEXT, colon=True)),
  (
    PiiType.marital_status,
    labeled(r"marital status|tình trạng hôn nhân|hôn nhân", FREE_TEXT, colon=True),
  ),
  (
    PiiType.hometown,
    labeled(r"hometown|place of origin|quê quán|nguyên quán", FREE_TEXT, colon=True),
  ),
  (PiiType.ethnicity, labeled(r"ethnicity|ethnic group|dân tộc", FREE_TEXT, colon=True)),
  # A health-check page is medical through and through, so its title takes everything up to the
  # next CV section or the end of the page. Refusing it instead would send every candidate who
  # attaches the routine pre-employment check to manual triage.
  (
    PiiType.health,
    re.compile(
      rf"^[^\S\n]*(?:(?:phụ lục|appendix)[^\S\n]*[:.]?[^\S\n]*)?(?:{HEALTH_CHECK})[^\n]*"
      rf"(?:\n(?![^\S\n]*(?:{SECTIONS})[^\S\n]*:?[^\S\n]*$)[^\n]*)*",
      re.IGNORECASE | re.MULTILINE,
    ),
  ),
  (
    PiiType.health,
    re.compile(
      rf"(?:^|(?<=[.!?]))[^\S\n]*(?:[•*-][^\S\n]*)?(?P<value>[^\s.!?][^.!?\n]*?(?<!\w)(?:{CONDITION})(?!\w)"
      r"[^.!?\n]*[.!?]?)",
      re.IGNORECASE | re.MULTILINE,
    ),
  ),
  (
    PiiType.health,
    labeled(
      r"health(?: status| condition)?|(?:tình trạng )?sức kh(?:ỏe|oẻ)", FREE_TEXT, colon=True
    ),
  ),
  (
    PiiType.salary,
    labeled(
      r"(?:expected |current |desired )?salary|(?:mức )?lương(?: mong muốn| hiện tại)?",
      FREE_TEXT,
      colon=True,
    ),
  ),
)


# In the work history: `Company: Employer` or `Role at Employer (dates)`.
EMPLOYER = re.compile(
  r"^(?:company|employer|công ty)[^\S\n]*:[^\S\n]*(?P<labeled>[^\n]*\S)"
  r"|(?<!\w)(?:at|tại)[^\S\n]+(?P<after_at>[^,(|\n]*[^\s,(|])",
  re.IGNORECASE,
)
LETTER = re.compile(r"[^\W\d_]")


@dataclass(frozen=True)
class Hit:
  type: PiiType
  start: int
  end: int


def name_pattern(name: CandidateName) -> re.Pattern[str]:
  """Two or more of the name's words, accented or not, in any order and case."""
  words = {
    unicodedata.normalize("NFC", word)
    for part in (
      name.family,
      name.middle,
      name.given,
      name.family_accent_free,
      name.middle_accent_free,
      name.given_accent_free,
    )
    for word in part.split()
  }
  word = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
  return re.compile(rf"(?<!\w)(?:{word})(?:[ \t]+(?:{word}))+(?!\w)", re.IGNORECASE)


def employers(pages: Sequence[str]) -> set[str]:
  """The employer names the work-history section gives, wherever the section falls.

  A line there names its employer as `Company: Employer`, `Role at Employer (dates)` or
  `Employer | Role | dates`.
  """
  found: set[str] = set()
  in_work_history = False
  for line in "\n".join(pages).splitlines():
    heading = line.strip().rstrip(":")
    if WORK_HISTORY.fullmatch(heading) or OTHER_SECTION.fullmatch(heading):
      in_work_history = WORK_HISTORY.fullmatch(heading) is not None
    elif not in_work_history:
      continue
    elif match := EMPLOYER.search(line):
      found.add(match["labeled"] or match["after_at"])
    elif "|" in line and (fields := [f.strip() for f in line.split("|") if LETTER.search(f)]):
      found.add(fields[0])
  return found


def any_of(phrases: set[str]) -> re.Pattern[str]:
  """Any of the phrases as whole words, in any case and spacing."""
  alternatives = sorted((r"\s+".join(map(re.escape, p.split())) for p in phrases), key=len)
  return re.compile(rf"(?<!\w)(?:{'|'.join(reversed(alternatives))})(?!\w)", re.IGNORECASE)


def detect(page: str, detectors: Detectors) -> list[Hit]:
  """Every hit, in reading order. Where hits overlap, the one starting first (then the longest)
  is kept and the rest are dropped; what a dropped hit leaves behind is caught by the check."""
  ranked = sorted(
    (match.start(group), -len(match[group]), order, Hit(type, *match.span(group)))
    for order, (type, pattern) in enumerate(detectors)
    for match in pattern.finditer(page)
    for group in ["value" if "value" in pattern.groupindex else 0]
  )
  kept: list[Hit] = []
  for *_, hit in ranked:
    if not kept or hit.start >= kept[-1].end:
      kept.append(hit)
  return kept


def same_value_key(type: PiiType, text: str) -> str:
  """What makes two spellings of one value the same value, so they share a marker."""
  if type is PiiType.candidate_name:
    return "the candidate"
  if type is PiiType.phone:
    digits = re.sub(r"\D", "", text)
    return "0" + digits[2:] if text.startswith("+") else digits
  if type in (PiiType.github, PiiType.linkedin):
    return re.sub(r"^(?:https?://)?(?:www\.)?|/$", "", text.casefold())
  return " ".join(text.casefold().split())


def redact(pages: Sequence[str], *, name: CandidateName, profile: Profile) -> RedactionResult:
  """Remove the personal data `profile` names from a CV's extracted text, page by page.

  Pages come back NFC-normalized, with each value replaced by its marker.
  """
  pages = [unicodedata.normalize("NFC", page) for page in pages]
  detectors = [(PiiType.candidate_name, name_pattern(name)), *PATTERNS]
  if profile is Profile.guest and (names := employers(pages)):
    detectors.append((PiiType.employer, any_of(names)))
  markers: dict[tuple[PiiType, str], str] = {}
  counts: dict[PiiType, int] = {}
  findings: list[Finding] = []
  redacted: list[str] = []
  for number, page in enumerate(pages, start=1):
    parts: list[str] = []
    cursor = 0
    for hit in detect(page, detectors):
      key = (hit.type, same_value_key(hit.type, page[hit.start : hit.end]))
      if key not in markers:
        counts[hit.type] = counts.get(hit.type, 0) + 1
        markers[key] = f"[PII_{hit.type.value.upper()}_{counts[hit.type]:02d}]"
      parts += [page[cursor : hit.start], markers[key]]
      cursor = hit.end
      findings.append(Finding(hit.type, number, markers[key]))
    redacted.append("".join([*parts, page[cursor:]]))
  residuals = tuple(
    Residual(hit.type, number)
    for number, page in enumerate(redacted, start=1)
    for hit in detect(page, detectors)
  )
  if residuals:
    return Refused(residuals=residuals)
  return Redacted(pages=tuple(redacted), findings=tuple(findings))
