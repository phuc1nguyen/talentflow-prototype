"""Read a consented CV's text layer page by page, in reading order and without its hidden text.

Both callers read every CV through `read_text_pages`: the Stage 04 worker before Redaction and the
model, and the 05 approval, which builds the pages a guest reviewer sees.

A shown string is hidden when a reader of the printed page could not see it, by any rule in
`HIDDEN`: near-white with no opaque, non-white area or image painted last under it; under 3 pt;
with its middle outside the visible box or a clip path; transparent through its graphics state;
invisible (render mode 3 or 7) with no image under it; or inside an XObject that is neither a form
nor an image, which pypdf extracts and viewers do not draw. The invisible rule is narrower than
"unless the page holds an image" on purpose: a scan's page image lies under its whole OCR layer,
while a logo in a corner says nothing about text elsewhere. Hidden strings never reach a caller.
A CV with `HIDDEN_TEXT_THRESHOLD` or more hidden characters is refused as `PdfRefusal.hidden_text`,
so a person reads it and a model never does (the EVAL-25 case in the data room's
`05_tech_sandbox/sandbox/ai_kit/golden_eval_dataset.csv`). A hidden string inside a form XObject
refuses the CV at any length, because pypdf extracts a form whole and cannot leave it out.

A string's middle is the middle of its glyphs with trailing spaces left out, so the spaces Word pads
a line with do not carry it off the page. An area lies under a string when it covers the string's
middle within the clip in force where it was painted: a filled path under its fill rule, its curves
taken as their control points; an image over the box it is placed in; a shading over an explicit
clip narrower than the visible box. An unclipped shading backs nothing, because it may paint the
whole page or none of it.

A page whose text has a gutter, a vertical band no text crosses over most of the text's height,
with each column at least `COLUMN_MIN_SHARE` of the text's width, reads the lines above the band,
its left column top to bottom, its right column, then the lines below (EVAL-09 in the same file).
Right-aligned dates and tab-stopped labels are narrower, so their pages read as pypdf extracts
them, as does any other page.

Each page's content stream, and every form XObject it draws, is walked once to place every shown
string (`_Run`); a page that draws more than `FORM_INVOCATIONS_MAX` form XObjects is unreadable,
as is a CV whose operations walked and areas tested under its strings pass `WORK_MAX` in all.
The page text is then pypdf's own extraction of the content stream with the strings a reading
leaves out removed, so spacing, line breaks and font decoding stay pypdf's. Visible text inside a
form XObject always reads and takes no part in finding columns: on a column page it reads with the
first part, so a headline a form draws can land after the left column.

Known limits: text squashed flat by `Tz` or the text matrix, black text a white area paints over
later, stroke-only text, a Separation, DeviceN or Pattern fill, white images, and text outside a
non-rectangular clip path but inside its bounding box all read as visible. A wide label column, as
in a Europass CV, may still read as a column of its own. A superscript under 3 pt is hidden, and
LibreOffice draws a 5 pt superscript at about 2.9 pt, so 20 such characters refuse the CV. A
clipped shading backs its whole clip whatever it paints, an off-page or white one included. Curves
count as their control polygon, so text in the gap between a curve and its control points can count
as backed.
"""

import logging
import math
from bisect import bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from io import BytesIO
from typing import Any

from pypdf import PageObject, PdfReader
from pypdf.generic import (
  ArrayObject,
  ByteStringObject,
  ContentStream,
  DecodedStreamObject,
  DictionaryObject,
  NameObject,
  PdfObject,
  StreamObject,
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
COLUMN_MIN_SHARE = 0.2
"""The narrower column's least share of its block's width; aligned dates or labels are narrower."""
EDGE_LINES_MAX = 8
"""Lines above or below the columns, such as a full-width header, that a gutter may skip."""
FORM_DEPTH_MAX = 16
FORM_INVOCATIONS_MAX = 1000
"""Form XObjects a page may draw in all, nested ones included, before it is unreadable."""
WORK_MAX = 200_000
"""Operations walked plus areas tested under a string, per CV, before it is unreadable."""

type Matrix = tuple[float, float, float, float, float, float]
type Rgb = tuple[float, float, float]
type Box = tuple[float, float, float, float]
type Point = tuple[float, float]
type Polygon = tuple[Point, ...]
type Operation = tuple[list[Any], bytes]

IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)
LETTER: Box = (0, 0, 612, 792)
BLACK: Rgb = (0, 0, 0)
SHOW = frozenset({b"Tj", b"TJ", b"'", b'"'})
FILL = frozenset({b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
EVEN_ODD = frozenset({b"f*", b"B*", b"b*"})
CURVES = {b"l": 2, b"c": 6, b"v": 4, b"y": 4}
DEVICE_COMPONENTS = {"/DeviceGray": 1, "/DeviceRGB": 3, "/DeviceCMYK": 4}


@dataclass(frozen=True)
class _Run:
  """One shown string, placed in user space."""

  op: int | None
  """Its show operation in the page's content stream, or None inside a form XObject."""
  x0: float
  x1: float
  middle: float
  """The horizontal middle of its glyphs, trailing spaces left out: what clips and areas test."""
  y: float
  size: float
  fill: Rgb | None
  mode: int
  alpha: float
  clip: Box
  """The visible box, narrowed by every clip path in force."""
  backed: bool
  """Whether the last filled area or image drawn under its middle, before it, was opaque and not
  white; worked out only for a near-white string, which alone needs it."""
  drawn: bool
  """False inside an XObject other than a form or an image, which viewers do not draw."""
  characters: int
  """Shown codes other than spaces."""


def _inside(box: Box, x: float, y: float) -> bool:
  return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _winding(polygon: Polygon, x: float, y: float) -> int:
  """How many times the closed polygon winds around the point, counterclockwise positive."""
  total = 0
  for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
    if (y0 <= y) != (y1 <= y):
      left = (x1 - x0) * (y - y0) - (x - x0) * (y1 - y0)
      total += 1 if y1 > y0 and left > 0 else -1 if y1 < y0 and left < 0 else 0
  return total


@dataclass(frozen=True)
class _Area:
  """A filled path or an image in user space, with curves as their control points."""

  outline: tuple[Polygon, ...]
  even_odd: bool
  clip: Box
  """The clip in force where it was painted, narrowed to the outline's bounds."""
  opaque: bool
  """Whether it is opaque and not white."""

  def covers(self, x: float, y: float) -> bool:
    if not _inside(self.clip, x, y):
      return False
    winding = sum(_winding(polygon, x, y) for polygon in self.outline)
    return winding % 2 == 1 if self.even_odd else winding != 0


@dataclass
class _Reading:
  """What reading one CV shares across its pages: the work it has left and each form's
  operations, parsed once."""

  pdf: Any
  work_left: int = WORK_MAX
  forms: dict[int, tuple[StreamObject, list[Operation]]] = field(
    default_factory=dict[int, tuple[StreamObject, list[Operation]]]
  )

  def spend(self, work: int) -> None:
    self.work_left -= work
    if self.work_left < 0:
      raise ValueError("the CV takes too much work to read")

  def operations(self, form: StreamObject) -> list[Operation]:
    if (parsed := self.forms.get(id(form))) is None:
      parsed = self.forms[id(form)] = form, ContentStream(form, self.pdf).operations
    return parsed[1]

  def covering(self, areas: Iterable[_Area], x: float, y: float) -> _Area | None:
    """The first of the areas that covers the point, spending one unit of work per area tested."""
    tested = 0
    for area in areas:
      tested += 1
      if area.covers(x, y):
        self.spend(tested)
        return area
    self.spend(tested)
    return None


@dataclass(frozen=True)
class _PageFacts:
  images: tuple[_Area, ...]
  reading: _Reading


def _near_white(fill: Rgb | None) -> bool:
  return fill is not None and min(fill) >= NEAR_WHITE


HIDDEN: dict[str, Callable[[_Run, _PageFacts], bool]] = {
  "near_white": lambda run, _: _near_white(run.fill) and not run.backed,
  "tiny": lambda run, _: run.size < SMALLEST_VISIBLE_SIZE,
  "off_page": lambda run, _: not _inside(run.clip, run.middle, run.y),
  "undrawn": lambda run, _: not run.drawn,
  # Black text this transparent blends to near-white over a white page.
  "transparent": lambda run, _: run.alpha <= 1 - NEAR_WHITE,
  # A scan's OCR layer is invisible by design; the image under it is what a reader sees.
  "invisible": lambda run, page: (
    run.mode in (3, 7) and page.reading.covering(page.images, run.x0, run.y) is None
  ),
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


def _apply(m: Matrix, x: float, y: float) -> Point:
  return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _bounds(points: Iterable[Point]) -> Box:
  xs, ys = zip(*points, strict=True)
  return min(xs), min(ys), max(xs), max(ys)


def _intersect(a: Box, b: Box) -> Box:
  return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _number(value: Any) -> float | None:
  return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _numbers(operands: Sequence[Any], count: int) -> tuple[float, ...] | None:
  values = [_number(value) for value in operands]
  if len(values) != count or None in values:
    return None
  return tuple(value for value in values if value is not None)


def _matrix(values: Sequence[float]) -> Matrix:
  return values[0], values[1], values[2], values[3], values[4], values[5]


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


def _array(value: Any) -> list[Any]:
  """The dereferenced items of an array, or none for anything else."""
  items = _resolved(value)
  return [_resolved(item) for item in items] if isinstance(items, ArrayObject) else []


def _entry(dictionary: DictionaryObject, key: str, name: Any) -> Any:
  """`dictionary[key][name]`, dereferenced, or None."""
  inner = _resolved(dictionary.get(key))
  if not isinstance(name, str) or not isinstance(inner, DictionaryObject):
    return None
  return _resolved(inner.get(name))


def _components(space: Any, resources: DictionaryObject) -> int | None:
  """How many numbers set a color in this fill color space, or None for one not read here."""
  if not isinstance(space, str):
    return None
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


type _Widths = tuple[tuple[int, int, float], ...]


def _cid_widths(items: list[Any]) -> _Widths:
  """A CIDFont's /W, in both its `c [w1 w2 ...]` and its `cfirst clast w` forms."""
  spans: list[tuple[int, int, float]] = []
  n = 0
  while n + 1 < len(items) and isinstance(first := items[n], int):
    then = items[n + 1]
    if isinstance(then, ArrayObject):
      widths = [_number(_resolved(width)) for width in then]
      spans += [(first + k, first + k, w) for k, w in enumerate(widths) if w is not None]
      n += 2
    elif isinstance(then, int) and n + 2 < len(items) and (w := _number(items[n + 2])) is not None:
      spans.append((first, then, w))
      n += 3
    else:
      break
  return tuple(sorted(spans))


@dataclass(frozen=True)
class _Font:
  widths: _Widths = ()
  """Code ranges `(first, last, width)`, sorted by first."""
  missing: float = 500
  code_bytes: int = 1

  @staticmethod
  def of(font: Any) -> _Font:
    if not isinstance(font, DictionaryObject):
      return _Font()
    if font.get("/Subtype") == "/Type0":
      descendants = _array(font.get("/DescendantFonts"))
      cid = descendants[0] if descendants else None
      if not isinstance(cid, DictionaryObject):
        return _Font(missing=1000, code_bytes=2)
      default = _number(_resolved(cid.get("/DW")))
      return _Font(_cid_widths(_array(cid.get("/W"))), 1000 if default is None else default, 2)
    first = _resolved(font.get("/FirstChar"))
    first = first if isinstance(first, int) else 0
    widths = [_number(width) for width in _array(font.get("/Widths"))]
    return _Font(tuple((first + n, first + n, w) for n, w in enumerate(widths) if w is not None))

  def codes(self, data: bytes) -> list[int]:
    if self.code_bytes == 1:
      return list(data)
    return [int.from_bytes(data[n : n + 2]) for n in range(0, len(data) - 1, 2)]

  def width(self, code: int) -> float:
    """Glyph space advance in thousandths of the font size."""
    index = bisect_right(self.widths, code, key=lambda span: span[0]) - 1
    return self.widths[index][2] if index >= 0 and code <= self.widths[index][1] else self.missing


@dataclass
class _Graphics:
  clip: Box
  ctm: Matrix = IDENTITY
  fill: Rgb | None = BLACK
  components: int | None = 1
  alpha: float = 1
  mode: int = 0
  drawn: bool = True
  font: _Font = field(default_factory=_Font)
  size: float = 0
  char_spacing: float = 0
  word_spacing: float = 0
  scale: float = 1
  leading: float = 0
  rise: float = 0

  def advance(self, codes: list[int]) -> float:
    """How far showing the codes moves the text position, in text space."""
    spaces = codes.count(32) if self.font.code_bytes == 1 else 0
    glyphs = sum(map(self.font.width, codes))
    return (
      glyphs / 1000 * self.size + len(codes) * self.char_spacing + spaces * self.word_spacing
    ) * self.scale


@dataclass
class _Walk:
  """The state machine that places each shown string of one page, form XObjects included."""

  resources: DictionaryObject
  reading: _Reading
  visible: Box
  state: _Graphics
  saved: list[_Graphics] = field(default_factory=list[_Graphics])
  tm: Matrix = IDENTITY
  line: Matrix = IDENTITY
  subpaths: list[list[Point]] = field(default_factory=list[list[Point]])
  clipping: bool = False
  painted: list[_Area] = field(default_factory=list[_Area])
  """Every filled area and image so far, in paint order."""
  images: list[_Area] = field(default_factory=list[_Area])
  forms: list[int] = field(default_factory=list[int])
  """The form XObjects being walked, outermost first."""
  invocations: int = 0
  runs: list[_Run] = field(default_factory=list[_Run])

  def _corners(self, x0: float, y0: float, x1: float, y1: float) -> Polygon:
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return tuple(_apply(self.state.ctm, x, y) for x, y in corners)

  def _box(self, x0: float, y0: float, x1: float, y1: float) -> Box:
    return _bounds(self._corners(x0, y0, x1, y1))

  def _move(self, tx: float, ty: float) -> None:
    self.line = self.tm = _multiply((1, 0, 0, 1, tx, ty), self.line)

  def _backed(self, x: float, y: float) -> bool:
    area = self.reading.covering(reversed(self.painted), x, y)
    return area is not None and area.opaque

  def _area(
    self, outline: tuple[Polygon, ...], *, even_odd: bool = False, opaque: bool = True
  ) -> _Area | None:
    """Paint the outline within the clip, unless the clip leaves none of it or it is not drawn."""
    if not self.state.drawn:
      return None
    clip = _intersect(self.state.clip, _bounds(point for polygon in outline for point in polygon))
    if clip[0] > clip[2] or clip[1] > clip[3]:
      return None
    area = _Area(outline, even_odd, clip, opaque)
    self.painted.append(area)
    return area

  def _paint(self, *, fill: bool, even_odd: bool = False) -> None:
    state = self.state
    outline = tuple(tuple(points) for points in self.subpaths if points)
    if fill and state.alpha > 1 - NEAR_WHITE and outline:
      opaque = not _near_white(state.fill)
      self._area(outline, even_odd=even_odd, opaque=opaque)
    if self.clipping and (points := [point for path in self.subpaths for point in path]):
      state.clip = _intersect(state.clip, _bounds(points))
    self.clipping = False
    self.subpaths = []

  def _xobject(self, name: Any) -> None:
    xobject = _entry(self.resources, "/XObject", name)
    if not isinstance(xobject, StreamObject):
      return
    match _resolved(xobject.get("/Subtype")):
      case "/Image":
        self._image()
      case "/Form":
        self._form(xobject, drawn=True)
      case None:  # pypdf extracts nothing from an XObject without a subtype
        pass
      case _:
        self._form(xobject, drawn=False)

  def _image(self) -> None:
    if (area := self._area((self._corners(0, 0, 1, 1),))) is not None:
      self.images.append(area)

  def _shading(self) -> None:
    clip = self.state.clip
    if clip != self.visible:
      self._area(((clip[:2], (clip[2], clip[1]), clip[2:], (clip[0], clip[3])),))

  def _form(self, form: StreamObject, *, drawn: bool) -> None:
    self.invocations += 1
    if self.invocations > FORM_INVOCATIONS_MAX:
      raise ValueError("the page draws too many form XObjects")
    if id(form) in self.forms or len(self.forms) >= FORM_DEPTH_MAX:
      raise ValueError("form XObjects nest in a cycle or too deep")
    outer = self.resources, self.state, self.saved, self.subpaths
    matrix = _numbers(_array(form.get("/Matrix")), 6)
    ctm = _multiply(_matrix(matrix or IDENTITY), self.state.ctm)
    self.state = replace(self.state, ctm=ctm, drawn=self.state.drawn and drawn)
    if (bbox := _numbers(_array(form.get("/BBox")), 4)) is not None:
      self.state.clip = _intersect(self.state.clip, self._box(*bbox))
    resources = _resolved(form.get("/Resources"))
    if isinstance(resources, DictionaryObject):
      self.resources = resources
    self.saved, self.subpaths = [], []
    self.forms.append(id(form))
    for operands, operator in self.reading.operations(form):
      self.step(None, operands, operator)
    self.forms.pop()
    self.resources, self.state, self.saved, self.subpaths = outer

  def _show(self, index: int | None, operands: Sequence[Any]) -> None:
    state = self.state
    advance = ink_end = 0.0
    characters = 0
    for item in operands:
      if isinstance(item, int | float):
        advance -= item / 1000 * state.size * state.scale
      elif isinstance(item, TextStringObject | ByteStringObject):
        data = item.original_bytes if isinstance(item, TextStringObject) else bytes(item)
        codes = state.font.codes(data)
        inked = len(data.rstrip(b" ")) if state.font.code_bytes == 1 else len(codes)
        advance += state.advance(codes[:inked])
        if inked:
          ink_end = advance
        advance += state.advance(codes[inked:])
        characters += len(codes) - (codes.count(32) if state.font.code_bytes == 1 else 0)
    placed = _multiply(self.tm, state.ctm)
    x0, y = _apply(placed, 0, state.rise)
    x1, _ = _apply(placed, advance, state.rise)
    middle, _ = _apply(placed, ink_end / 2, state.rise)
    size = abs(state.size) * math.hypot(placed[2], placed[3])
    self.runs.append(
      _Run(
        index,
        min(x0, x1),
        max(x0, x1),
        middle,
        y,
        size,
        state.fill,
        state.mode,
        state.alpha,
        state.clip,
        _near_white(state.fill) and self._backed(middle, y + size / 3),
        state.drawn,
        characters,
      )
    )
    self.tm = _multiply((1, 0, 0, 1, advance, 0), self.tm)

  def step(self, index: int | None, operands: list[Any], operator: bytes) -> None:
    self.reading.spend(1)
    state = self.state
    match operator:
      case b"q":
        self.saved.append(replace(state))
      case b"Q" if self.saved:
        self.state = self.saved.pop()
      case b"cm":
        if (m := _numbers(operands, 6)) is not None:
          state.ctm = _multiply(_matrix(m), state.ctm)
      case b"g" | b"rg" | b"k":
        if (values := _numbers(operands, {b"g": 1, b"rg": 3, b"k": 4}[operator])) is not None:
          state.components, state.fill = len(values), _rgb(values)
      case b"cs" if operands:
        state.components = _components(operands[0], self.resources)
        state.fill = BLACK if state.components else None
      case b"sc" | b"scn":
        values = _numbers(operands, state.components or -1)
        state.fill = _rgb(values) if values is not None else None
      case b"gs" if operands:
        gstate = _entry(self.resources, "/ExtGState", operands[0])
        if isinstance(gstate, DictionaryObject):
          alpha = _number(_resolved(gstate.get("/ca")))
          state.alpha = state.alpha if alpha is None else alpha
      case b"Tr":
        if (values := _numbers(operands, 1)) is not None:
          state.mode = int(values[0])
      case b"Tf" if len(operands) == 2:
        state.font = _Font.of(_entry(self.resources, "/Font", operands[0]))
        state.size = _number(operands[1]) or 0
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
          self.tm = self.line = _matrix(m)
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
      case b"m":
        if (point := _numbers(operands, 2)) is not None:
          self.subpaths.append([_apply(state.ctm, *point)])
      case b"l" | b"c" | b"v" | b"y":
        count = CURVES[operator]
        if (values := _numbers(operands, count)) is not None:
          points = [_apply(state.ctm, values[n], values[n + 1]) for n in range(0, count, 2)]
          if self.subpaths:
            self.subpaths[-1].extend(points)
          else:
            self.subpaths.append(points)
      case b"re":
        if (values := _numbers(operands, 4)) is not None:
          x, y, w, h = values
          self.subpaths.append(list(self._corners(x, y, x + w, y + h)))
      case b"W" | b"W*":
        self.clipping = True
      case b"n" | b"S" | b"s":
        self._paint(fill=False)
      case _ if operator in FILL:
        self._paint(fill=True, even_odd=operator in EVEN_ODD)
      case b"sh":
        self._shading()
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
  # Bytes, not the parsed operations, so pypdf decodes each string through its font as it does for
  # an untouched page; parsed strings are already decoded and skip the font's encoding.
  contents = DecodedStreamObject()
  contents.set_data(stream.get_data())
  page[NameObject("/Contents")] = contents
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


def _width(runs: Iterable[_Run]) -> float:
  runs = list(runs)
  return max(run.x1 for run in runs) - min(run.x0 for run in runs)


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
    if min(len(_lines(left)), len(_lines(right))) >= COLUMN_MIN_LINES and min(
      _width(left), _width(right)
    ) >= COLUMN_MIN_SHARE * _width(block_runs):
      above = tuple(run for line in lines[:start] for run in line)
      below = tuple(run for line in lines[end:] for run in line)
      return _Columns(above, left, right, below)
  return None


def _visible_box(page: PageObject) -> Box:
  """The crop box within the media box; a missing or malformed media box reads as letter size."""
  media, crop = (_numbers(_array(page.get(key))[:4], 4) for key in ("/MediaBox", "/CropBox"))
  box = LETTER if media is None else _rectangle(media)
  return box if crop is None else _intersect(box, _rectangle(crop))


def _rectangle(corners: Sequence[float]) -> Box:
  x0, y0, x1, y1 = corners
  return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _ops(runs: Iterable[_Run]) -> set[int]:
  return {run.op for run in runs if run.op is not None}


def _read_page(page: PageObject, reading: _Reading) -> tuple[str, int] | PdfRefusal:
  """The page's text in reading order and how many hidden characters it left out, or the refusal
  of a string hidden inside a form XObject, which pypdf extracts whole."""
  contents = page.get_contents()
  if contents is None:
    return page.extract_text(), 0
  resources = _resolved(page.get("/Resources"))
  operations: list[Operation] = contents.operations
  walk = _Walk(
    resources if isinstance(resources, DictionaryObject) else DictionaryObject(),
    reading,
    visible := _visible_box(page),
    _Graphics(visible),
  )
  for index, (operands, operator) in enumerate(operations):
    walk.step(index, operands, operator)
  facts = _PageFacts(tuple(walk.images), reading)
  hidden: list[_Run] = []
  shown: list[_Run] = []
  for run in walk.runs:
    (hidden if _hidden(run, facts) else shown).append(run)
  if any(run.op is None and run.characters for run in hidden):
    return PdfRefusal.hidden_text
  visible = [run for run in shown if run.op is not None]
  columns = _columns(visible) if visible else None
  if not hidden and columns is None:
    return page.extract_text(), 0
  hidden_text = _extract(page, operations, _ops(hidden), forms=False)
  hidden_count = sum(not char.isspace() for char in hidden_text)
  if columns is None:
    return _extract(page, operations, _ops(visible), forms=True), hidden_count
  parts = [part for part in (columns.above, columns.left, columns.right, columns.below) if part]
  texts = [_extract(page, operations, _ops(part), forms=n == 0) for n, part in enumerate(parts)]
  return "\n".join(text for text in texts if text), hidden_count


def read_text_pages(content: bytes) -> tuple[str, ...] | PdfRefusal:
  # Parser diagnostics may contain source material. Callers provide their own safe status.
  logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)
  read: list[tuple[str, int]] = []
  try:
    pdf = PdfReader(BytesIO(content), strict=True)
    if pdf.is_encrypted:
      return PdfRefusal.unreadable
    reading = _Reading(pdf)
    for page in pdf.pages:
      result = _read_page(page, reading)
      if isinstance(result, PdfRefusal):
        return result
      read.append(result)
  except Exception:  # the CV's bytes are untrusted; nothing they hold may raise past the reader
    return PdfRefusal.unreadable
  if sum(hidden for _, hidden in read) >= HIDDEN_TEXT_THRESHOLD:
    return PdfRefusal.hidden_text
  pages = tuple(text for text, _ in read)
  return pages if any(page.strip() for page in pages) else PdfRefusal.unreadable
