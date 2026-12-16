"""The Evaluation page marks each Evidence quote on the model-safe page it cites."""

from unicodedata import normalize

from talentflow.adapters.http.screening.evidence import evidence_view
from talentflow.core.screening.inference import Evaluation, Evidence
from talentflow.core.screening.model import Band

PAGES = (
  "Skills:\n  SQL   joins for reconciliation\nQueue workers",
  "",
  normalize("NFD", "Đối soát nhật ký / audit trail reconciliation"),
)


def _evaluation(*matched: Evidence, pages: tuple[str, ...] = PAGES) -> Evaluation:
  return Evaluation("synthetic-policy-v1", 0.5, Band.low, matched, (), "synthetic-model", pages)


def test_each_quote_is_marked_and_anchored_on_its_own_page() -> None:
  view = evidence_view(
    _evaluation(
      Evidence("sql", 1, "SQL joins for reconciliation"),
      Evidence("audit", 3, "Đối soát nhật ký"),
    )
  )

  first, blank, third = view.pages
  assert [cited.anchor for cited in view.cited] == ["evidence-1", "evidence-2"]
  assert [segment.text for segment in first.segments if segment.marked] == [
    "SQL   joins for reconciliation"
  ]
  assert next(segment for segment in first.segments if segment.marked).anchor == "evidence-1"
  assert "".join(segment.text for segment in first.segments) == PAGES[0]
  assert blank.blank and not blank.segments
  assert [(segment.text, segment.anchor) for segment in third.segments if segment.marked] == [
    (normalize("NFC", "Đối soát nhật ký"), "evidence-2")
  ]
  assert view.pages_read == 2


def test_overlapping_quotes_share_one_mark_and_each_keeps_an_anchor() -> None:
  view = evidence_view(
    _evaluation(
      Evidence("sql", 1, "SQL joins"),
      Evidence("joins", 1, "joins for reconciliation"),
      Evidence("again", 1, "SQL joins for"),
    )
  )

  (page, _, _) = view.pages
  marked = [segment for segment in page.segments if segment.marked]
  assert "".join(segment.text for segment in marked) == "SQL   joins for reconciliation"
  anchors = {segment.anchor for segment in page.segments} - {None}
  assert [cited.anchor for cited in view.cited] == ["evidence-1", "evidence-2", "evidence-1"]
  assert anchors == {"evidence-1", "evidence-2"}


def test_an_evaluation_saved_without_pages_still_lists_its_evidence() -> None:
  view = evidence_view(_evaluation(Evidence("sql", 1, "SQL joins"), pages=()))

  assert view.pages == () and view.pages_read == 0
  assert [cited.anchor for cited in view.cited] == [None]
