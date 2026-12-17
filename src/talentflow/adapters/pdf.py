"""Read a consented CV's text layer page by page, in reading order and without its hidden text.

Both callers read every CV through `read_text_pages`: the Stage 04 worker before Redaction and the
model, and the 05 approval, which builds the pages a guest reviewer sees.

A shown string is hidden when a reader of the printed page could not see it, by any rule in
`HIDDEN`. Hidden strings never reach a caller. A CV with `HIDDEN_TEXT_THRESHOLD` or more hidden
characters is refused as `PdfRefusal.hidden_text`, so a person reads it and a model never does
(the EVAL-25 case in the data room's `05_tech_sandbox/sandbox/ai_kit/golden_eval_dataset.csv`).

A page whose text has a gutter, a vertical band no text crosses over most of the text's height,
reads the lines above the band, its left column top to bottom, its right column, then the lines
below (EVAL-09 in the same file). Any other page reads exactly as pypdf extracts it.

Each page's content stream is walked once to place every shown string (`_Run`). The page text is
then pypdf's own extraction of the content stream with the strings a reading leaves out removed, so
spacing and line breaks stay pypdf's. Text inside form XObjects is not placed and always reads.
"""

import logging
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from io import BytesIO
from typing import Any

from pypdf import PageObject, PdfReader
from pypdf.errors import PyPdfError
from pypdf.generic import (
  ArrayObject,
  ByteStringObject,
  ContentStream,
  DictionaryObject,
  NameObject,
  PdfObject,
  TextStringObject,
)


class PdfRefusal(StrEnum):
  unreadable = "unreadable"
  hidden_text = "hidden_text"


HIDDEN_TEXT_THRESHOLD = 20
"""Hidden characters per CV at which it is refused; fewer are dropped as stray template text."""
NEAR_WHITE = 0.95
SMALLEST_VISIBLE_SIZE = 3.0
GUTTER_MIN_WIDTH = 12.0
GUTTER_MIN_SHARE = 0.5
COLUMN_MIN_LINES = 3
EDGE_LINES_MAX = 8
"""Lines above or below the columns, such as a full-width header, that a gutter may skip."""

type Matrix = tuple[float, float, float, float, float, float]
type Rgb = tuple[float, float, float]
type Box = tuple[float, float, float, float]
type Operation = tuple[list[Any], bytes]

IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)
BLACK: Rgb = (0, 0, 0)
SHOW = frozenset({b"Tj", b"TJ", b"'", b'"'})
FILL = frozenset({b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
DEVICE_COMPONENTS = {"/DeviceGray": 1, "/DeviceRGB": 3, "/DeviceCMYK": 4}


@dataclass(frozen=True)
class _Run:
  """One shown string, placed in user space."""

  op: int
  x0: float
  x1: float
  y: float
  size: float
  fill: Rgb | None
  mode: int
  backed: bool
  """A non-white filled box or an image was drawn under its middle before it."""


@dataclass(frozen=True)
class _PageFacts:
  box: Box
  has_image: bool


def _inside(box: Box, x: float, y: float) -> bool:
  return box[0] <= x <= box[2] and box[1] <= y <= box[3]


HIDDEN: dict[str, Callable[[_Run, _PageFacts], bool]] = {
  "near_white": lambda run, _: (
    run.fill is not None and min(run.fill) >= NEAR_WHITE and not run.backed
  ),
  "tiny": lambda run, _: run.size < SMALLEST_VISIBLE_SIZE,
  "off_page": lambda run, page: not _inside(page.box, run.x0, run.y),
  # A scan's OCR layer is invisible by design; the image is what a reader sees.
  "invisible": lambda run, page: run.mode in (3, 7) and not page.has_image,
}


def _hidden(run: _Run, page: _PageFacts) -> bool:
  return any(rule(run, page) for rule in HIDDEN.values())


def _multiply(m: Matrix, n: Matrix) -> Matrix:
  a, b, c, d, e, f = m
  p, q, r, s, t, u = n
  return (
    a * p + b * r,
    a * q + b * s,
    c * p + d * r,
    c * q + d * s,
    e * p + f * r + t,
    e * q + f * s + u,
  )


def _apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
  return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _numbers(operands: Sequence[Any], count: int) -> tuple[float, ...] | None:
  if len(operands) != count or not all(
    isinstance(value, int | float) and not isinstance(value, bool) for value in operands
  ):
    return None
  return tuple(float(value) for value in operands)


def _rgb(components: tuple[float, ...]) -> Rgb | None:
  match components:
    case (gray,):
      return gray, gray, gray
    case (r, g, b):
      return r, g, b
    case (c, m, y, k):
      return (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    case _:
      return None


def _resolved(value: Any) -> Any:
  return value.get_object() if isinstance(value, PdfObject) else value


def _entry(dictionary: DictionaryObject, key: str, name: Any) -> Any:
  """`dictionary[key][name]`, dereferenced, or None."""
  inner = _resolved(dictionary.get(key))
  return _resolved(inner.get(name)) if isinstance(inner, DictionaryObject) else None


def _components(space: Any, resources: DictionaryObject) -> int | None:
  """How many numbers set a color in this fill color space, or None for one not read here."""
  definition = space if space in DEVICE_COMPONENTS else _entry(resources, "/ColorSpace", space)
  if isinstance(definition, str):
    return DEVICE_COMPONENTS.get(definition)
  if not isinstance(definition, ArrayObject) or not definition:
    return None
  match definition[0]:
    case "/CalGray":
      return 1
    case "/CalRGB":
      return 3
    case "/ICCBased" if len(definition) > 1:
      profile = _resolved(definition[1])
      n = profile.get("/N") if isinstance(profile, DictionaryObject) else None
      return n if n in (1, 3, 4) else None
    case _:
      return None


@dataclass(frozen=True)
class _Font:
  first: int = 0
  widths: tuple[float, ...] = ()
  missing: float = 500
  code_bytes: int = 1

  @staticmethod
  def of(font: Any) -> _Font:
    if not isinstance(font, DictionaryObject):
      return _Font()
    if font.get("/Subtype") == "/Type0":
      return _Font(missing=1000, code_bytes=2)
    widths = _resolved(font.get("/Widths"))
    first = font.get("/FirstChar", 0)
    return _Font(
      first if isinstance(first, int) else 0,
      tuple(float(w) for w in widths if isinstance(w, int | float))
      if isinstance(widths, ArrayObject)
      else (),
    )

  def advance(self, data: bytes) -> tuple[float, int]:
    """Glyph space advance in thousandths of the font size, and the spaces, for a string."""
    if self.code_bytes == 2:
      return self.missing * (len(data) // 2), 0
    total = 0.0
    for code in data:
      index = code - self.first
      total += self.widths[index] if 0 <= index < len(self.widths) else self.missing
    return total, data.count(b" ")


@dataclass
class _Graphics:
  ctm: Matrix = IDENTITY
  fill: Rgb | None = BLACK
  components: int | None = 1
  mode: int = 0
  font: _Font = field(default_factory=_Font)
  size: float = 0
  char_spacing: float = 0
  word_spacing: float = 0
  scale: float = 1
  leading: float = 0
  rise: float = 0


@dataclass
class _Walk:
  """The state machine that places each shown string of one content stream."""

  resources: DictionaryObject
  state: _Graphics = field(default_factory=_Graphics)
  saved: list[_Graphics] = field(default_factory=list[_Graphics])
  tm: Matrix = IDENTITY
  line: Matrix = IDENTITY
  path: list[Box] = field(default_factory=list[Box])
  backgrounds: list[Box] = field(default_factory=list[Box])
  has_image: bool = False
  runs: list[_Run] = field(default_factory=list[_Run])

  def _box(self, x: float, y: float, w: float, h: float) -> Box:
    corners = [
      _apply(self.state.ctm, cx, cy) for cx, cy in ((x, y), (x + w, y), (x, y + h), (x + w, y + h))
    ]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return min(xs), min(ys), max(xs), max(ys)

  def _move(self, tx: float, ty: float) -> None:
    self.line = self.tm = _multiply((1, 0, 0, 1, tx, ty), self.line)

  def _xobject(self, name: Any) -> None:
    xobject = _entry(self.resources, "/XObject", name)
    if isinstance(xobject, DictionaryObject) and xobject.get("/Subtype") == "/Image":
      self._image()

  def _image(self) -> None:
    self.has_image = True
    self.backgrounds.append(self._box(0, 0, 1, 1))

  def _show(self, index: int, operands: Sequence[Any]) -> None:
    state = self.state
    advance = 0.0
    for item in operands:
      if isinstance(item, int | float):
        advance -= item / 1000 * state.size * state.scale
      elif isinstance(item, TextStringObject | ByteStringObject):
        data = item.original_bytes if isinstance(item, TextStringObject) else bytes(item)
        glyphs, spaces = state.font.advance(data)
        count = len(data) // state.font.code_bytes
        advance += (
          glyphs / 1000 * state.size + count * state.char_spacing + spaces * state.word_spacing
        ) * state.scale
    placed = _multiply(self.tm, state.ctm)
    x0, y = _apply(placed, 0, state.rise)
    x1, _ = _apply(placed, advance, state.rise)
    size = state.size * math.hypot(placed[2], placed[3])
    middle = ((x0 + x1) / 2, y + size / 3)
    self.runs.append(
      _Run(
        index,
        min(x0, x1),
        max(x0, x1),
        y,
        size,
        state.fill,
        state.mode,
        any(_inside(box, *middle) for box in self.backgrounds),
      )
    )
    self.tm = _multiply((1, 0, 0, 1, advance, 0), self.tm)

  def step(self, index: int, operands: list[Any], operator: bytes) -> None:
    state = self.state
    match operator:
      case b"q":
        self.saved.append(replace(state))
      case b"Q" if self.saved:
        self.state = self.saved.pop()
      case b"cm":
        if (m := _numbers(operands, 6)) is not None:
          state.ctm = _multiply((m[0], m[1], m[2], m[3], m[4], m[5]), state.ctm)
      case b"g" | b"rg" | b"k":
        if (values := _numbers(operands, {b"g": 1, b"rg": 3, b"k": 4}[operator])) is not None:
          state.components, state.fill = len(values), _rgb(values)
      case b"cs" if operands:
        state.components = _components(operands[0], self.resources)
        state.fill = BLACK if state.components else None
      case b"sc" | b"scn":
        values = _numbers(operands, state.components or -1)
        state.fill = _rgb(values) if values is not None else None
      case b"Tr":
        if (values := _numbers(operands, 1)) is not None:
          state.mode = int(values[0])
      case b"Tf" if len(operands) == 2:
        state.font = _Font.of(_entry(self.resources, "/Font", operands[0]))
        state.size = float(operands[1]) if isinstance(operands[1], int | float) else 0
      case b"Tc" | b"Tw" | b"Tz" | b"TL" | b"Ts":
        if (values := _numbers(operands, 1)) is not None:
          match operator:
            case b"Tc":
              state.char_spacing = values[0]
            case b"Tw":
              state.word_spacing = values[0]
            case b"Tz":
              state.scale = values[0] / 100
            case b"TL":
              state.leading = values[0]
            case _:
              state.rise = values[0]
      case b"BT":
        self.tm = self.line = IDENTITY
      case b"Tm":
        if (m := _numbers(operands, 6)) is not None:
          self.tm = self.line = (m[0], m[1], m[2], m[3], m[4], m[5])
      case b"Td" | b"TD":
        if (values := _numbers(operands, 2)) is not None:
          if operator == b"TD":
            state.leading = -values[1]
          self._move(*values)
      case b"T*":
        self._move(0, -state.leading)
      case b"Tj":
        self._show(index, operands[:1])
      case b"TJ" if operands and isinstance(operands[0], list):
        self._show(index, operands[0])  # pyright: ignore[reportUnknownArgumentType]
      case b"'":
        self._move(0, -state.leading)
        self._show(index, operands[:1])
      case b'"' if len(operands) == 3:
        if (spacing := _numbers(operands[:2], 2)) is not None:
          state.word_spacing, state.char_spacing = spacing
        self._move(0, -state.leading)
        self._show(index, operands[2:])
      case b"re":
        if (values := _numbers(operands, 4)) is not None:
          self.path.append(self._box(*values))
      case b"n" | b"S" | b"s":
        self.path.clear()
      case _ if operator in FILL:
        if state.fill is None or min(state.fill) < NEAR_WHITE:
          self.backgrounds.extend(self.path)
        self.path.clear()
      case b"Do" if operands:
        self._xobject(operands[0])
      case b"INLINE IMAGE":
        self._image()
      case _:
        pass


def _without_text(operation: Operation) -> list[Operation]:
  """The operation with its string left out, keeping the line it moves to."""
  operands, operator = operation
  match operator:
    case b"'":
      return [([], b"T*")]
    case b'"':
      return [([operands[0]], b"Tw"), ([operands[1]], b"Tc"), ([], b"T*")]
    case _:
      return []


def _extract(
  page: PageObject, operations: Sequence[Operation], keep: Iterable[int], *, forms: bool
) -> str:
  """pypdf's text for the page as if only the strings at the `keep` operations were shown, and the
  text of its form XObjects if `forms`. It replaces the page's content stream in place."""
  kept = set(keep)
  filtered: list[Operation] = []
  for index, operation in enumerate(operations):
    if operation[1] in SHOW and index not in kept:
      filtered.extend(_without_text(operation))
    elif operation[1] == b"Do" and not forms:
      continue
    else:
      filtered.append(operation)
  stream = ContentStream(None, page.pdf)
  stream.operations = filtered
  page[NameObject("/Contents")] = stream
  return page.extract_text()


@dataclass(frozen=True)
class _Columns:
  above: tuple[_Run, ...]
  left: tuple[_Run, ...]
  right: tuple[_Run, ...]
  below: tuple[_Run, ...]


def _lines(runs: Iterable[_Run]) -> list[list[_Run]]:
  """Runs grouped by baseline, top line first."""
  grouped: list[list[_Run]] = []
  for run in sorted(runs, key=lambda run: -run.y):
    if grouped and abs(grouped[-1][0].y - run.y) <= max(1.0, run.size / 4):
      grouped[-1].append(run)
    else:
      grouped.append([run])
  return grouped


def _gutter(runs: Sequence[_Run]) -> tuple[float, float] | None:
  """The widest band at least `GUTTER_MIN_WIDTH` wide that no run crosses."""
  best: tuple[float, float] | None = None
  ordered = sorted(runs, key=lambda run: run.x0)
  reach = ordered[0].x1
  for run in ordered[1:]:
    if run.x0 - reach >= GUTTER_MIN_WIDTH and (best is None or run.x0 - reach > best[1] - best[0]):
      best = (reach, run.x0)
    reach = max(reach, run.x1)
  return best


def _columns(runs: Sequence[_Run]) -> _Columns | None:
  """The largest block of whole lines, most of the text's height, that a gutter splits."""
  lines = _lines(runs)
  height = lines[0][0].y - lines[-1][0].y
  edges = range(min(EDGE_LINES_MAX, len(lines)) + 1)
  spans = sorted(
    ((top, len(lines) - bottom) for top in edges for bottom in edges),
    key=lambda span: span[0] - span[1],
  )
  for start, end in spans:
    block = lines[start:end]
    if (
      len(block) < 2 * COLUMN_MIN_LINES
      or block[0][0].y - block[-1][0].y < GUTTER_MIN_SHARE * height
    ):
      continue
    block_runs = [run for line in block for run in line]
    band = _gutter(block_runs)
    if band is None:
      continue
    left = tuple(run for run in block_runs if run.x1 <= band[0])
    right = tuple(run for run in block_runs if run.x0 >= band[1])
    if min(len(_lines(left)), len(_lines(right))) >= COLUMN_MIN_LINES:
      above = tuple(run for line in lines[:start] for run in line)
      below = tuple(run for line in lines[end:] for run in line)
      return _Columns(above, left, right, below)
  return None
  height = lines[0][0].y - lines[-1][0].y
  edges = range(min(EDGE_LINES_MAX, len(lines)) + 1)
  for start, end in sorted(
    ((top, len(lines) - bottom) for top in edges for bottom in edges),
    key=lambda span: span[0] - span[1],
  ):
    block = lines[start:end]
    if (
      len(block) >= 2 * COLUMN_MIN_LINES
      and block[0][0].y - block[-1][0].y >= GUTTER_MIN_SHARE * height
    ):
      block_runs = [run for line in block for run in line]
      band = _gutter(block_runs)
      if band is None:
        continue
      left = tuple(run for run in block_runs if run.x1 <= band[0])
      right = tuple(run for run in block_runs if run.x0 >= band[1])
      if min(len(_lines(left)), len(_lines(right))) >= COLUMN_MIN_LINES:
        return _Columns(
          tuple(run for line in lines[:start] for run in line),
          left,
          right,
          tuple(run for line in lines[end:] for run in line),
        )
  return None


def _visible_box(page: PageObject) -> Box:
  crop, media = page.cropbox, page.mediabox
  return (
    max(float(crop.left), float(media.left)),
    max(float(crop.bottom), float(media.bottom)),
    min(float(crop.right), float(media.right)),
    min(float(crop.top), float(media.top)),
  )


def _read_page(page: PageObject) -> tuple[str, int]:
  """The page's text in reading order, and how many hidden characters it left out."""
  contents = page.get_contents()
  resources = _resolved(page.get("/Resources"))
  if contents is None or not isinstance(resources, DictionaryObject):
    return page.extract_text(), 0
  operations: list[Operation] = contents.operations
  walk = _Walk(resources)
  for index, (operands, operator) in enumerate(operations):
    walk.step(index, operands, operator)
  facts = _PageFacts(_visible_box(page), walk.has_image)
  hidden = [run for run in walk.runs if _hidden(run, facts)]
  visible = [run for run in walk.runs if not _hidden(run, facts)]
  columns = _columns(visible) if visible else None
  if not hidden and columns is None:
    return page.extract_text(), 0
  hidden_text = _extract(page, operations, (run.op for run in hidden), forms=False)
  hidden_count = sum(not char.isspace() for char in hidden_text)
  if columns is None:
    return _extract(page, operations, (run.op for run in visible), forms=True), hidden_count
  parts = [part for part in (columns.above, columns.left, columns.right, columns.below) if part]
  texts = [
    _extract(page, operations, (run.op for run in part), forms=n == 0)
    for n, part in enumerate(parts)
  ]
  return "\n".join(text for text in texts if text), hidden_count


def read_text_pages(content: bytes) -> tuple[str, ...] | PdfRefusal:
  # Parser diagnostics may contain source material. Callers provide their own safe status.
  logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)
  try:
    pdf = PdfReader(BytesIO(content), strict=True)
    if pdf.is_encrypted:
      return PdfRefusal.unreadable
    read = [_read_page(page) for page in pdf.pages]
  except PyPdfError, ValueError:
    return PdfRefusal.unreadable
  if sum(hidden for _, hidden in read) >= HIDDEN_TEXT_THRESHOLD:
    return PdfRefusal.hidden_text
  pages = tuple(text for text, _ in read)
  return pages if any(page.strip() for page in pages) else PdfRefusal.unreadable
