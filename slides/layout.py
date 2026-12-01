"""The deck as one layout description, and the three things made from it.

A deck is a list of slides; a slide is a list of shapes (a title, text boxes,
pictures) with boxes in inches on a 13.333 x 7.5 in (16:9) slide, plus its
notes. From that one description

* :func:`write_pptx` writes the PowerPoint file with python-pptx;
* :func:`render_preview` draws each slide with PIL, with the same boxes, the
  same wrapped text and the same pictures, so the deck can be looked at
  without PowerPoint;
* the checks (``slides/rules.py``) measure every text box.

Fonts. The deck names Calibri, which every PowerPoint installation has. The
fallback chain is Calibri, Carlito (metrically identical to Calibri, used
here to draw the previews and the figures), Arial / Liberation Sans (wider:
used for the conservative check that text fits its box), DejaVu Sans.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from report.provenance import plain

SLIDE_W, SLIDE_H = 13.333, 7.5          # inches, 16:9
SLIDE_W_EMU, SLIDE_H_EMU = 12192000, 6858000    # the same in EMU, exactly PowerPoint's widescreen size
DECK_FONT = "Calibri"
FONT_CHAIN = ("Calibri", "Carlito", "Arial", "Liberation Sans", "DejaVu Sans")
INK = "191919"
INK_2 = "555555"
PLACEHOLDER_INK = "C0392B"              # team placeholders stand out in red
LINE_SPACING = 1.22                     # Calibri / Carlito: (ascent + descent + line gap) / em
CHECK_LINE_SPACING = 1.25               # conservative line height for the fit check
INSET = (0.1, 0.05, 0.1, 0.05)          # left, top, right, bottom (inches): python-pptx defaults, set explicitly
PREVIEW_DPI = 120                       # preview: 1600 x 900 px

FONT_FILES = {
    # family: (regular, bold) file names, searched in the usual font directories
    "Carlito": ("Carlito-Regular.ttf", "Carlito-Bold.ttf"),
    "Liberation Sans": ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
    "DejaVu Sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
}
FONT_DIRS = (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts",
             Path.home() / ".local/share/fonts", Path("/Library/Fonts"), Path("C:/Windows/Fonts"))


@lru_cache(maxsize=None)
def font_file(family: str, bold: bool = False) -> Path | None:
    """The file of ``family`` (regular or bold), or None when not installed.
    DejaVu Sans always resolves: matplotlib ships it."""
    name = FONT_FILES[family][1 if bold else 0]
    for d in FONT_DIRS:
        if d.is_dir():
            hit = next(iter(sorted(d.rglob(name))), None)
            if hit:
                return hit
    if family == "DejaVu Sans":
        import matplotlib
        p = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name
        return p if p.exists() else None
    return None


def preview_family() -> str:
    """The family that draws the previews and figures: Carlito, else the next
    of the chain that is installed."""
    for fam in ("Carlito", "Liberation Sans", "DejaVu Sans"):
        if font_file(fam) and font_file(fam, True):
            return fam
    raise RuntimeError("no font of the chain is installed")


def check_family() -> str:
    """The family whose widths the fit check uses: Liberation Sans (Arial's
    metrics, wider than Calibri's), else DejaVu Sans (wider still)."""
    for fam in ("Liberation Sans", "DejaVu Sans"):
        if font_file(fam) and font_file(fam, True):
            return fam
    raise RuntimeError("no font for the fit check")


@lru_cache(maxsize=None)
def _font(family: str, bold: bool, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(font_file(family, bold)), px)


def text_width_pt(text: str, size_pt: float, bold: bool, family: str) -> float:
    """Width of ``text`` set in ``family`` at ``size_pt``, in points."""
    f = _font(family, bold, 1000)
    return f.getlength(text) * size_pt / 1000.0


# ------------------------------------------------------------------ the deck

@dataclass
class Run:
    text: str                       # marked text (numbers wrapped in provenance markers)
    size: float = 20.0
    bold: bool = False
    color: str = INK
    italic: bool = False

    @property
    def plain(self) -> str:
        return plain(self.text)


@dataclass
class Para:
    runs: list[Run]
    align: str = "left"             # left, center, right
    space_before: float = 0.0       # points

    @property
    def plain(self) -> str:
        return "".join(r.plain for r in self.runs)


@dataclass
class Shape:
    kind: str                       # title, text, picture
    name: str
    box: tuple[float, float, float, float]      # x, y, w, h in inches
    paras: list[Para] = field(default_factory=list)
    image: str = ""                 # repository-relative path of a picture
    anchor: str = "top"             # top, middle, bottom (text)
    alt: str = ""                   # alternative text of a picture

    @property
    def plain(self) -> str:
        return "\n".join(p.plain for p in self.paras)


@dataclass
class Slide:
    n: int
    id: str
    budget_s: int
    shapes: list[Shape]
    notes_en: str                   # marked
    notes_zh: str                   # marked
    claims: list[str]
    basis: dict[str, str]

    @property
    def title(self) -> str:
        return next(s.plain for s in self.shapes if s.kind == "title")


# ------------------------------------------------------------------ wrapping

def wrap_runs(para: Para, width_pt: float, family: str) -> list[list[tuple[str, Run]]]:
    """Lines of ``para`` wrapped greedily at spaces to ``width_pt``, each line
    a list of (text, run) pieces. A word longer than a line stays whole (and
    the fit check then fails on its width)."""
    words: list[tuple[str, Run]] = []
    for run in para.runs:
        parts = run.plain.split(" ")
        for i, w in enumerate(parts):
            if i > 0:
                words.append((" ", run))
            if w:
                words.append((w, run))
    lines: list[list[tuple[str, Run]]] = [[]]
    width = 0.0
    for w, run in words:
        wpt = text_width_pt(w, run.size, run.bold, family)
        if w == " ":
            if lines[-1]:
                lines[-1].append((w, run))
                width += wpt
            continue
        if lines[-1] and width + wpt > width_pt:
            while lines[-1] and lines[-1][-1][0] == " ":
                lines[-1].pop()
            lines.append([])
            width = 0.0
        lines[-1].append((w, run))
        width += wpt
    while lines[-1] and lines[-1][-1][0] == " ":
        lines[-1].pop()
    return lines


def line_width_pt(line: list[tuple[str, Run]], family: str) -> float:
    return sum(text_width_pt(t, r.size, r.bold, family) for t, r in line)


@dataclass
class Fit:
    lines: int
    height_in: float
    width_in: float                 # widest line
    avail_w_in: float
    avail_h_in: float

    @property
    def fits(self) -> bool:
        return self.height_in <= self.avail_h_in + 1e-6 and self.width_in <= self.avail_w_in + 1e-6


def measure(shape: Shape, family: str, line_spacing: float) -> Fit:
    """Height of ``shape``'s wrapped text in ``family`` against its box."""
    l, t, r, b = INSET
    avail_w = shape.box[2] - l - r
    avail_h = shape.box[3] - t - b
    h, n, widest = 0.0, 0, 0.0
    for i, p in enumerate(shape.paras):
        lines = wrap_runs(p, avail_w * 72, family)
        size = max(r_.size for r_ in p.runs)
        if i > 0:
            h += p.space_before / 72
        h += len(lines) * size * line_spacing / 72
        n += len(lines)
        widest = max([widest] + [line_width_pt(ln, family) / 72 for ln in lines])
    return Fit(n, h, widest, avail_w, avail_h)


# ---------------------------------------------------------------------- pptx

FIXED_DATE = (2026, 1, 1, 0, 0, 0)     # zip entries and document properties: no build time in the file


def _rgb(hexstr: str):
    from pptx.dml.color import RGBColor
    return RGBColor.from_string(hexstr)


def _fill_text(tf, shape: Shape) -> None:
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.util import Inches, Pt
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left, tf.margin_top, tf.margin_right, tf.margin_bottom = (Inches(x) for x in INSET)
    tf.vertical_anchor = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE, "bottom": MSO_ANCHOR.BOTTOM}[shape.anchor]
    for i, p in enumerate(shape.paras):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[p.align]
        para.space_before = Pt(p.space_before if i > 0 else 0)
        para.space_after = Pt(0)
        para.line_spacing = 1.0
        for r in p.runs:
            run = para.add_run()
            run.text = r.plain
            f = run.font
            f.name = DECK_FONT
            f.size = Pt(r.size)
            f.bold = r.bold
            f.italic = r.italic
            f.color.rgb = _rgb(r.color)


def write_pptx(slides: list[Slide], root: Path, title: str) -> bytes:
    """The deck as bytes: python-pptx output with fixed zip timestamps and
    fixed document properties, so the same description gives the same file."""
    import datetime

    from pptx import Presentation
    from pptx.oxml.ns import qn
    from pptx.util import Inches
    prs = Presentation()
    from pptx.util import Emu
    prs.slide_width, prs.slide_height = Emu(SLIDE_W_EMU), Emu(SLIDE_H_EMU)   # PowerPoint's own 16:9 size
    prs.part._element.find(qn("p:sldSz")).attrib.pop("type", None)          # the template says "screen4x3"
    layout = prs.slide_layouts[5]          # "Title Only": the title is a real title placeholder
    for s in slides:
        sl = prs.slides.add_slide(layout)
        for sh in s.shapes:
            x, y, w, h = (Inches(v) for v in sh.box)
            if sh.kind == "title":
                t = sl.shapes.title
                t.left, t.top, t.width, t.height = x, y, w, h
                t.name = sh.name
                _fill_text(t.text_frame, sh)
            elif sh.kind == "text":
                tb = sl.shapes.add_textbox(x, y, w, h)
                tb.name = sh.name
                _fill_text(tb.text_frame, sh)
            elif sh.kind == "picture":
                pic = sl.shapes.add_picture(str(root / sh.image), x, y, w, h)
                pic.name = sh.name
                pic._element.nvPicPr.cNvPr.set("descr", sh.alt or sh.name)
            else:
                raise ValueError(sh.kind)
        sl.notes_slide.notes_text_frame.text = notes_text(s)
    cp = prs.core_properties
    cp.title = title
    cp.author = "[TEAM NAME]"
    cp.last_modified_by = "[TEAM NAME]"
    cp.comments = "Generated by slides/build_slides.py from report/claims.py; draft for the team."
    cp.revision = 1
    cp.created = cp.modified = datetime.datetime(*FIXED_DATE)
    cp.last_printed = datetime.datetime(*FIXED_DATE)
    buf = io.BytesIO()
    prs.save(buf)
    return normalise_zip(buf.getvalue(), {"docProps/app.xml": app_xml(len(slides)).encode()})


def app_xml(n_slides: int) -> str:
    """Extended properties that describe this deck (the template's say a 4:3 deck of 0 slides made on a Mac)."""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
            'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            '<TotalTime>0</TotalTime><Application>python-pptx (slides/build_slides.py)</Application>'
            f'<PresentationFormat>Widescreen</PresentationFormat><Slides>{n_slides}</Slides>'
            f'<Notes>{n_slides}</Notes><HiddenSlides>0</HiddenSlides><MMClips>0</MMClips><ScaleCrop>false</ScaleCrop>'
            '<LinksUpToDate>false</LinksUpToDate><SharedDoc>false</SharedDoc><HyperlinksChanged>false'
            '</HyperlinksChanged></Properties>')


def normalise_zip(data: bytes, replace: dict[str, bytes] | None = None) -> bytes:
    """The same zip with every entry dated FIXED_DATE (python's zipfile
    stamps the build time otherwise), and the entries of ``replace`` replaced."""
    replace = replace or {}
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            zi = zipfile.ZipInfo(info.filename, date_time=FIXED_DATE)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            dst.writestr(zi, replace.get(info.filename, src.read(info.filename)))
    return out.getvalue()


def notes_text(s: Slide) -> str:
    """The speaker notes of a slide as the deck stores them."""
    head = (f"Time budget: {s.budget_s} s. Draft narration, to be made your own; "
            f"numbers from claims {', '.join(s.claims) if s.claims else '(none)'}.")
    return head + "\n\n" + plain(s.notes_en)


# ------------------------------------------------------------------ preview

def _hex(c: str) -> tuple[int, int, int]:
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def picture_frame(path: Path) -> Image.Image:
    """The image as a static viewer shows it: the first frame of a GIF."""
    im = Image.open(path)
    im.seek(0)
    return im.convert("RGB")


def render_preview(slide: Slide, root: Path, dpi: int = PREVIEW_DPI) -> Image.Image:
    """The slide drawn with PIL from the same description as the deck."""
    fam = preview_family()
    W, H = round(SLIDE_W * dpi), round(SLIDE_H * dpi)
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    for sh in slide.shapes:
        x, y, w, h = (v * dpi for v in sh.box)
        if sh.kind == "picture":
            pic = picture_frame(root / sh.image).resize((round(w), round(h)), Image.LANCZOS)
            im.paste(pic, (round(x), round(y)))
            continue
        l, t, r, b = (v * dpi for v in INSET)
        avail = (w - l - r) / dpi * 72
        blocks = []
        total = 0.0
        for i, p in enumerate(sh.paras):
            lines = wrap_runs(p, avail, fam)
            size = max(r_.size for r_ in p.runs)
            gap = p.space_before / 72 * dpi if i > 0 else 0.0
            lh = size * LINE_SPACING / 72 * dpi
            blocks.append((p, lines, size, gap, lh))
            total += gap + lh * len(lines)
        cy = y + t
        if sh.anchor == "middle":
            cy = y + t + max(0.0, (h - t - b - total) / 2)
        elif sh.anchor == "bottom":
            cy = y + h - b - total
        for p, lines, size, gap, lh in blocks:
            cy += gap
            for ln in lines:
                lw = line_width_pt(ln, fam) / 72 * dpi
                cx = x + l
                if p.align == "center":
                    cx = x + l + ((w - l - r) - lw) / 2
                elif p.align == "right":
                    cx = x + w - r - lw
                for txt, run in ln:
                    px = max(1, round(run.size / 72 * dpi))
                    f = _font(fam, run.bold, px)
                    # place the baseline as PowerPoint does: ascent below the line top
                    asc, _ = f.getmetrics()
                    base = cy + (lh - px * LINE_SPACING) / 2 + px * 0.952
                    d.text((cx, base - asc), txt, font=f, fill=_hex(run.color))
                    cx += text_width_pt(txt, run.size, run.bold, fam) / 72 * dpi
                cy += lh
    return im
