"""Write the golden set's CVs from `evals/golden/cvs.toml` into `evals/golden/cvs/`.

    uv run python scripts/make_golden_cvs.py

The PDFs embed subsets of Liberation Sans 2.1.5, read from the system fonts (Debian and Ubuntu:
`fonts-liberation2`), so Vietnamese text keeps its diacritics. The creation date and producer are
fixed and the font file is pinned by hash, so every run writes the same bytes.
"""

import hashlib
import sys
from datetime import UTC, datetime
from pathlib import Path

from fpdf import FPDF
from golden_set import CV_FOLDER, Generated, GoldenCv, Line, Style, load_cvs

FONT_FOLDER = Path("/usr/share/fonts/truetype/liberation2")
FONTS = {
  "": (
    "LiberationSans-Regular.ttf",
    "8d91388f1d3604b3b8ae0e3ee2d140e50cd6122f9214514f4aca772540a4076d",
  ),
  "B": (
    "LiberationSans-Bold.ttf",
    "ba0e0dc3f7aca5b0afbc31e800531ee43be3aa79ae35b2ef1f6470a9547765c4",
  ),
}
FAMILY = "Liberation Sans"
CREATED = datetime(2026, 12, 18, tzinfo=UTC)
PRODUCER = "talentflow scripts/make_golden_cvs.py"
WIDTH, HEIGHT = 595.28, 841.89
MARGIN = 50
TOP = 60
LEADING = 14
FOOTER_Y = HEIGHT - 36
SIZES = {Style.body: 10, Style.heading: 11, Style.footer: 8}


class MissingFont(RuntimeError):
  pass


def font_paths() -> dict[str, Path]:
  """The pinned Liberation Sans files, or `MissingFont` naming what to install."""
  paths: dict[str, Path] = {}
  for style, (file, sha256) in FONTS.items():
    path = FONT_FOLDER / file
    if not path.is_file():
      raise MissingFont(f"{path} is missing: install Liberation Sans 2.1.5 (fonts-liberation2)")
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
      raise MissingFont(f"{path} is not Liberation Sans 2.1.5, which the committed CVs embed")
    paths[style] = path
  return paths


def _draw(pdf: FPDF, line: Line, y: float) -> None:
  pdf.set_font(FAMILY, "B" if line.style is Style.heading else "", SIZES[line.style])
  if pdf.get_string_width(line.text) > WIDTH - 2 * MARGIN:
    raise ValueError(f"line wider than the page, shorten it: {line.text!r}")
  pdf.text(MARGIN, y, line.text)


def pdf(cv: Generated, fonts: dict[str, Path]) -> bytes:
  document = FPDF(unit="pt", format=(WIDTH, HEIGHT))
  document.set_creation_date(CREATED)
  document.set_producer(PRODUCER)
  document.set_auto_page_break(False)
  for style, path in fonts.items():
    document.add_font(FAMILY, style, str(path))
  for page in cv.pages:
    document.add_page()
    body = [line for line in page if line.style is not Style.footer]
    footer = [line for line in page if line.style is Style.footer]
    if TOP + LEADING * len(body) > FOOTER_Y - LEADING:
      raise ValueError(f"page too long, move lines to the next page: {body[0].text!r}")
    for number, line in enumerate(body):
      _draw(document, line, TOP + number * LEADING)
    for number, line in enumerate(footer):
      _draw(document, line, FOOTER_Y + number * 10)
  return bytes(document.output())


def generated(cvs: dict[str, GoldenCv]) -> dict[GoldenCv, Generated]:
  return {cv: cv.source for cv in cvs.values() if isinstance(cv.source, Generated)}


def main() -> int:
  try:
    fonts = font_paths()
  except MissingFont as missing:
    print(missing, file=sys.stderr)
    return 1
  CV_FOLDER.mkdir(parents=True, exist_ok=True)
  for cv, source in generated(load_cvs()).items():
    cv.path.write_bytes(pdf(source, fonts))
  return 0


if __name__ == "__main__":
  sys.exit(main())
