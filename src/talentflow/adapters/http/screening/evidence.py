"""Lay the model-safe CV pages out with each Evidence quote marked where `verify` found it."""

from dataclasses import dataclass
from itertools import pairwise
from unicodedata import normalize

from talentflow.core.screening.inference import Evaluation, Evidence, locate


@dataclass(frozen=True)
class Segment:
  text: str
  marked: bool
  anchor: str | None


@dataclass(frozen=True)
class CvPage:
  number: int
  segments: tuple[Segment, ...]
  blank: bool


@dataclass(frozen=True)
class Cited:
  """A matched criterion and the fragment its page link scrolls to, if its page is stored."""

  evidence: Evidence
  anchor: str | None


@dataclass(frozen=True)
class EvidenceView:
  pages: tuple[CvPage, ...]
  cited: tuple[Cited, ...]
  pages_read: int


@dataclass
class _Marks:
  spans: set[tuple[int, int]]
  anchors: dict[int, str]


def _segments(text: str, marks: _Marks) -> tuple[Segment, ...]:
  cuts = sorted({0, len(text)} | {edge for span in marks.spans for edge in span})
  return tuple(
    Segment(
      text[left:right],
      any(start <= left and right <= end for start, end in marks.spans),
      marks.anchors.get(left),
    )
    for left, right in pairwise(cuts)
    if left < right
  )


def evidence_view(evaluation: Evaluation) -> EvidenceView:
  pages = evaluation.pages
  marks = [_Marks(set(), {}) for _ in pages]
  cited: list[Cited] = []
  for index, evidence in enumerate(evaluation.matched, start=1):
    if not 1 <= evidence.page <= len(pages):
      cited.append(Cited(evidence, None))
      continue
    span = locate(evidence.quote, pages[evidence.page - 1])
    if span is None:
      cited.append(Cited(evidence, f"page-{evidence.page}"))
      continue
    on_page = marks[evidence.page - 1]
    on_page.spans.add(span)
    cited.append(Cited(evidence, on_page.anchors.setdefault(span[0], f"evidence-{index}")))
  laid_out = tuple(
    CvPage(number, _segments(normalize("NFC", text), marks[number - 1]), not text.strip())
    for number, text in enumerate(pages, start=1)
  )
  return EvidenceView(laid_out, tuple(cited), sum(not page.blank for page in laid_out))
