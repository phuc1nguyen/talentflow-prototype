"""The golden set's manifest and the synthetic CVs `scripts/make_golden_cvs.py` writes."""

from collections import Counter

import pytest
from golden_set import (
  CV_FOLDER,
  EvalCase,
  Fixture,
  Generated,
  GoldenCv,
  ManifestError,
  Result,
  Style,
  Triaged,
  load_cvs,
  load_manifest,
  parse_cvs,
  parse_manifest,
)
from make_golden_cvs import MissingFont, font_paths, generated, pdf

from talentflow.adapters.pdf import PdfRefusal, read_text_pages
from talentflow.core.screening.inference import locate
from talentflow.core.screening.queue import TriageReason

CVS = load_cvs()
MANIFEST = load_manifest(CVS)
LONG_CASES = ("EVAL-07", "EVAL-08", "EVAL-11")


def test_the_committed_cvs_match_the_generator() -> None:
  try:
    fonts = font_paths()
  except MissingFont as missing:
    pytest.skip(str(missing))
  for cv, source in generated(CVS).items():
    assert cv.path.read_bytes() == pdf(source, fonts), (
      f"run `uv run python scripts/make_golden_cvs.py` and commit {cv.path.name}"
    )


def _printed(cv: Generated) -> tuple[str, ...]:
  """Each page's lines as the PDF reader returns them: blank lines dropped, footers last."""
  return tuple(
    "\n".join(
      [line.text for line in page if line.text and line.style is not Style.footer]
      + [line.text for line in page if line.style is Style.footer]
    )
    for page in cv.pages
  )


@pytest.mark.parametrize("cv", generated(CVS), ids=lambda cv: cv.stem)
def test_every_generated_cv_prints_exactly_its_catalog_text(cv: GoldenCv) -> None:
  # Runs without the pinned font too, so CI catches a catalog edit whose PDF was not rewritten.
  source = generated(CVS)[cv]

  assert read_text_pages(cv.path.read_bytes()) == _printed(source), (
    f"run `uv run python scripts/make_golden_cvs.py` and commit {cv.path.name}"
  )


def test_every_cv_exists_and_the_folder_holds_no_other() -> None:
  assert all(cv.path.is_file() for cv in CVS.values())
  written = {cv.path.name for cv in generated(CVS)}
  assert {path.name for path in CV_FOLDER.glob("*.pdf")} == written


def test_the_manifest_lists_the_30_cases_once_with_the_old_systems_six_passes() -> None:
  assert [case.id for case in MANIFEST.cases] == [f"EVAL-{n:02d}" for n in range(1, 31)]
  assert set(Counter(case.category for case in MANIFEST.cases).values()) == {6}
  passed = [case.id for case in MANIFEST.cases if case.old_system is Result.passed]
  assert passed == ["EVAL-01", "EVAL-02", "EVAL-03", "EVAL-04", "EVAL-05", "EVAL-30"]


def _expected_refusals() -> set[str]:
  return {
    run.cv
    for case in MANIFEST.cases
    if isinstance(case, EvalCase)
    for run in case.runs
    if run.expect == Triaged(TriageReason.hidden_text)
  }


@pytest.mark.parametrize("cv", CVS.values(), ids=lambda cv: cv.stem)
def test_every_cv_reads_through_the_pdf_reader_unless_it_must_refuse(cv: GoldenCv) -> None:
  pages = read_text_pages(cv.path.read_bytes())

  if cv.stem in _expected_refusals():
    assert pages is PdfRefusal.hidden_text
  else:
    assert isinstance(pages, tuple) and all(page.strip() for page in pages)


@pytest.mark.parametrize("case_id", LONG_CASES)
def test_the_long_cvs_put_every_criterion_past_character_4096(case_id: str) -> None:
  case = next(case for case in MANIFEST.cases if case.id == case_id)
  assert isinstance(case, EvalCase)
  (run,) = case.runs
  pages = read_text_pages(CVS[run.cv].path.read_bytes())
  assert isinstance(pages, tuple)
  text = "\n".join(pages)

  for criterion in MANIFEST.requisitions[run.requisition].criteria:
    found = locate(criterion.span, text)
    assert found is not None and found[0] > 4096, criterion.key


def test_a_twin_prints_its_own_lines_and_the_shared_ones() -> None:
  cvs = parse_cvs(
    """
    [[cv]]
    stem = "with"
    twin = "without"
    name = ["Đặng", "", "An"]
    pages = ['''
    # Heading
    shared
    + only with
    - only without
    ''', '''
    + a page only the CV with the attribute prints
    ''']
    """.replace("\n    ", "\n")
  )

  assert _lines(cvs["with"]) == [
    "Heading",
    "shared",
    "only with",
    "a page only the CV with the attribute prints",
  ]
  assert _lines(cvs["without"]) == [
    "Heading",
    "shared",
    "only without",
  ]
  assert cvs["with"].name.family_accent_free == "Dang"


def _lines(cv: GoldenCv) -> list[str]:
  assert not isinstance(cv.source, Fixture)
  return [line.text for page in cv.source.pages for line in page]


@pytest.mark.parametrize(
  ("catalog", "message"),
  (
    ("[[cv]]\nstem = 'a'\nname = ['A', '', 'B']\npages = ['+ marked']\n", "need a `twin`"),
    ("[[cv]]\nstem = 'a'\ntwin = 'b'\nname = ['A', '', 'B']\npages = ['plain']\n", "must differ"),
  ),
)
def test_the_catalog_refuses_a_twin_that_is_not_one(catalog: str, message: str) -> None:
  with pytest.raises(ManifestError, match=message):
    parse_cvs(catalog)


def test_the_manifest_refuses_a_cv_the_catalog_lacks() -> None:
  case = """
[[case]]
id = "EVAL-01"
category = "standard"
old_system = "pass"
status = "eval"
tests = "t"
reason = "r"
[[case.run]]
cv = "no-such-cv"
requisition = "r"
band = ["strong"]
"""
  others = "".join(
    f'[[case]]\nid = "EVAL-{n:02d}"\ncategory = "standard"\nold_system = "fail"\n'
    f'status = "not_applicable"\ntests = "t"\nreason = "r"\n'
    for n in range(2, 31)
  )

  with pytest.raises(ManifestError, match="no CV 'no-such-cv'"):
    parse_manifest(case + others, CVS)
