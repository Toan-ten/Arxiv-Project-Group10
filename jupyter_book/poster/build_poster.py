"""Build the M3 poster (one page, A2 portrait) as a PPTX file.

Content follows task M3-14 in docs/m3_completion_backlog_vi.md. Every number
carries the scope it was measured on. Values that are not yet verified stay as
TODO markers so the poster cannot show a figure the artifacts do not support.

Usage:
    python poster/build_poster.py            # write poster/poster_a2.pptx
    python poster/build_poster.py --check    # validate only, write nothing

The script validates its own output: no overlapping shapes, font floors of
24 pt (body) and 18 pt (subtext), no text overflow, and no non-ASCII
punctuation.
"""

from __future__ import annotations

import math
import re
import sys
import unicodedata
from pathlib import Path

import matplotlib
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Mm, Pt

# ---------------------------------------------------------------- geometry
PAGE_W_MM, PAGE_H_MM = 420, 594          # A2 portrait
MARGIN_MM = 15

TITLE_Y, TITLE_H = 13, 26
SUBTITLE_Y, SUBTITLE_H = 41, 12
SCOPE_Y, SCOPE_H = 54, 10
RULE_Y = 68

PANEL_TOP = 76
PANEL_COLS, PANEL_ROWS = 2, 3
COL_GAP, ROW_GAP = 12, 10
PANEL_W = (PAGE_W_MM - 2 * MARGIN_MM - COL_GAP) / 2
PANEL_H = (552 - PANEL_TOP - (PANEL_ROWS - 1) * ROW_GAP) / PANEL_ROWS

FOOTER_Y = 558
ACCENT_W = 3

# ---------------------------------------------------------------- typography
FONT = "Calibri"
FONT_CODE = "Consolas"
SIZE_TITLE = 52
SIZE_SUBTITLE = 26
SIZE_SCOPE = 20
SIZE_HEADING = 28
SIZE_BODY = 24
SIZE_FOOTER = 18

MIN_BODY_PT = 24
MIN_SUBTEXT_PT = 18

# ---------------------------------------------------------------- colour
INK = RGBColor(0x1A, 0x1A, 0x1A)
NAVY = RGBColor(0x10, 0x24, 0x3E)
PAPER = RGBColor(0xFF, 0xFF, 0xFF)
PANEL_FILL = RGBColor(0xF2, 0xF4, 0xF7)
RULE_GREY = RGBColor(0xC4, 0xCB, 0xD4)
TODO_INK = RGBColor(0x8A, 0x1C, 0x1C)
FOOTER_INK = RGBColor(0x33, 0x3A, 0x44)

# ---------------------------------------------------------------- content
# Diacritics are kept: the deliverable is in Vietnamese and the brief requires
# the official language. The no-uncommon-characters rule is applied to
# punctuation and symbols, not to the letters of the language.
TITLE = "Đối sánh trích dẫn arXiv - Nhóm 10"
SUBTITLE = "Introduction to Data Science (CSC14119)"
SCOPE = "Phạm vi số liệu: TODO - ghi rõ toàn nhóm hoặc theo từng thành viên."

# The one real display formula. Kept as LaTeX so it stays the single source of
# truth, and rendered to a picture at build time because PowerPoint has no
# LaTeX renderer. Simple inline quantities stay as plain text.
FORMULA_LATEX = (r"$\mathrm{MRR@5} = \frac{1}{|Q|} \sum_{i=1}^{|Q|} "
                 r"\frac{1}{\mathrm{rank}_i}$")
FORMULA_PNG = "formula_mrr.png"
FORMULA_H_MM = 26
FORMULA_SRC_PT = 40
FORMULA_DPI = 400

PANELS: list[tuple[str, list[str], str | None]] = [
    ("1. Bài toán", [
        "Ghép mỗi mục BibTeX đã chuẩn hóa ở M2 với một định danh arXiv "
        "trong metadata tham chiếu của M1.",
        "Mỗi bài có m mục BibTeX và n tham chiếu: ma trận ứng viên m x n, "
        "mỗi ô một nhãn nhị phân.",
        "Mô hình xếp hạng trả về 5 ứng viên cho từng mục, đo bằng MRR@5.",
    ], None),
    ("2. Dữ liệu và nhãn", [
        "Nhóm k = 4 thành viên.",
        "Nhãn thủ công: tối thiểu 5k = 20 bài, 100k = 400 mục, mỗi bài "
        "ít nhất 20 mục.",
        "Nhãn tự động: phủ tối thiểu 10% số bài còn lại.",
        "Chia tập: valid và test mỗi tập k = 4 bài thủ công và k = 4 bài "
        "tự động.",
    ], None),
    ("3. Đặc trưng", [
        "Độ tương đồng chuỗi trên tiêu đề sau khi bỏ markup LaTeX.",
        "Trùng khớp tác giả, năm công bố và định danh arXiv.",
        "Mỗi đặc trưng có lý do và một phân tích trên dữ liệu, sinh từ "
        "`scripts/m3_feature_report.py`.",
        "TODO - chèn hình phân tích đặc trưng.",
    ], None),
    ("4. Mô hình", [
        "Học có giám sát dạng xếp hạng trên từng cặp mục - tham chiếu.",
        "Huấn luyện trên tập train, chọn tham số trên valid, đọc test một lần "
        "sau khi chốt.",
        "TODO - tên mô hình, tham số và lý do chọn.",
    ], None),
    ("5. Kết quả MRR", [
        "TODO - MRR@5 trên valid và trên test, kèm baseline để so sánh.",
        "TODO - quy ước mẫu số cho mục không có đáp án.",
        "Test cần đủ số mục và đủ thành viên trước khi suy rộng.",
    ], FORMULA_LATEX),
    ("6. Lỗi và giới hạn", [
        "Nhóm lỗi: metadata thiếu hoặc sai, nhãn sai, thiếu ứng viên, tiêu đề "
        "gần giống, tác giả hoặc năm gây nhầm.",
        "TODO - hai ví dụ lỗi cụ thể.",
        "TODO - kết quả kiểm toán và cận trên tỉ lệ lỗi.",
        "TODO - nguồn tài liệu cho đặc trưng, mô hình và độ đo.",
        "Không đổi mẫu số để tăng điểm.",
    ], None),
]

FOOTER = [
    "TODO - liên kết repo công khai và bộ dữ liệu Hugging Face.",
    "Số liệu đọc từ `evaluation.json` và `benchmark_summary.json`; poster sinh "
    "bằng `poster/build_poster.py`.",
]


class Box:
    """A placed shape, tracked so the output can be validated."""

    def __init__(self, name, x, y, w, h, parent=None, kind="text", font_sizes=(),
                 fixed_lines=0, wrap_chars=None):
        self.name, self.x, self.y, self.w, self.h = name, x, y, w, h
        self.parent, self.kind = parent, kind
        self.font_sizes, self.fixed_lines, self.wrap_chars = font_sizes, fixed_lines, wrap_chars

    @property
    def rect(self):
        return (self.x, self.y, self.x + self.w, self.y + self.h)


def add_rect(slide, box: Box, fill, line=None, shape=MSO_SHAPE.RECTANGLE):
    shp = slide.shapes.add_shape(shape, Mm(box.x), Mm(box.y), Mm(box.w), Mm(box.h))
    # Drop the theme style reference. Without this, the renderer still applies
    # the theme's effect (a soft drop shadow) even when shadow.inherit is False,
    # which showed up as a grey hairline along the bottom edge of every panel.
    style = shp._element.find(qn('p:style'))
    if style is not None:
        shp._element.remove(style)
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(1)
    shp.shadow.inherit = False
    return shp


def _add_runs(para, text: str, size: int, bold: bool, colour) -> None:
    """Add runs for one paragraph.

    Two markers are interpreted rather than printed. A leading ``TODO - `` is set
    apart so a pending value cannot be mistaken for a finished one. Anything
    between backticks is set in a monospace face with the backticks removed,
    because literal backticks read as stray punctuation on a printed poster.
    """
    todo = text.startswith("TODO - ")
    ink = TODO_INK if todo else colour
    rest = text[len("TODO - "):] if todo else text

    if todo:
        head = para.add_run()
        head.text = "TODO - "
        head.font.size, head.font.bold, head.font.italic = Pt(size), True, True
        head.font.color.rgb, head.font.name = TODO_INK, FONT

    for part in re.split(r"(`[^`]+`)", rest):
        if not part:
            continue
        code = len(part) > 2 and part.startswith("`") and part.endswith("`")
        run = para.add_run()
        run.text = part[1:-1] if code else part
        run.font.size, run.font.bold = Pt(size), bold
        run.font.italic = todo
        run.font.color.rgb = ink
        run.font.name = FONT_CODE if code else FONT


def add_text(slide, box: Box, paragraphs, *, size, bold=False, colour=INK,
             align=PP_ALIGN.LEFT, space_after=8, line_spacing=1.0, pad=2):
    tb = slide.shapes.add_textbox(Mm(box.x), Mm(box.y), Mm(box.w), Mm(box.h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, side, Mm(pad))
    for idx, text in enumerate(paragraphs):
        para = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        para.alignment = align
        para.space_after = Pt(space_after)
        para.line_spacing = line_spacing
        _add_runs(para, text, size, bold, colour)
    box.font_sizes = box.font_sizes or ()
    return tb


def render_formula(latex: str, out: Path, *, fontsize: int = 40, dpi: int = 400) -> tuple[int, int]:
    """Render a LaTeX string to a transparent PNG and return its pixel size."""
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image

    fig = plt.figure(figsize=(0.01, 0.01))
    fig.text(0, 0, latex, fontsize=fontsize, color="#1A1A1A")
    fig.savefig(out, dpi=dpi, bbox_inches="tight", pad_inches=0.02, transparent=True)
    plt.close(fig)
    return Image.open(out).size


def add_formula(slide, latex: str, px: float, py: float, index: int, boxes: list) -> float:
    """Place the formula picture and return the y where panel text may resume."""
    png = Path(__file__).resolve().parent / FORMULA_PNG
    w_px, h_px = render_formula(latex, png)
    x, y = px + ACCENT_W + 4, py + 18
    w_mm = FORMULA_H_MM * w_px / h_px
    slide.shapes.add_picture(str(png), Mm(x), Mm(y), height=Mm(FORMULA_H_MM))
    boxes.append(Box(f"formula-{index}", x, y, w_mm, FORMULA_H_MM,
                     parent=f"panel-{index}", kind="image"))
    return y + FORMULA_H_MM


def build() -> tuple[Presentation, list[Box]]:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Mm(PAGE_W_MM), Mm(PAGE_H_MM)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    boxes: list[Box] = []

    # Header band
    bar = Box("header-bar", 0, 0, PAGE_W_MM, 8, kind="rect")
    add_rect(slide, bar, NAVY)
    boxes.append(bar)

    t = Box("title", MARGIN_MM, TITLE_Y, PAGE_W_MM - 2 * MARGIN_MM, TITLE_H)
    add_text(slide, t, [TITLE], size=SIZE_TITLE, bold=True, colour=NAVY,
             space_after=0, pad=0)
    t.font_sizes = (SIZE_TITLE,)
    boxes.append(t)

    s = Box("subtitle", MARGIN_MM, SUBTITLE_Y, PAGE_W_MM - 2 * MARGIN_MM, SUBTITLE_H)
    add_text(slide, s, [SUBTITLE], size=SIZE_SUBTITLE, colour=INK, space_after=0, pad=0)
    s.font_sizes = (SIZE_SUBTITLE,)
    boxes.append(s)

    sc = Box("scope", MARGIN_MM, SCOPE_Y, PAGE_W_MM - 2 * MARGIN_MM, SCOPE_H)
    add_text(slide, sc, [SCOPE], size=SIZE_SCOPE, colour=FOOTER_INK, space_after=0, pad=0)
    sc.font_sizes = (SIZE_SCOPE,)
    boxes.append(sc)

    rule = Box("header-rule", MARGIN_MM, RULE_Y, PAGE_W_MM - 2 * MARGIN_MM, 0.6, kind="rect")
    add_rect(slide, rule, RULE_GREY)
    boxes.append(rule)

    # Panels
    for index, (heading, body, formula) in enumerate(PANELS):
        row, col = divmod(index, PANEL_COLS)
        px = MARGIN_MM + col * (PANEL_W + COL_GAP)
        py = PANEL_TOP + row * (PANEL_H + ROW_GAP)

        panel = Box(f"panel-{index}", px, py, PANEL_W, PANEL_H, kind="rect")
        add_rect(slide, panel, PANEL_FILL)
        boxes.append(panel)

        accent = Box(f"accent-{index}", px, py, ACCENT_W, PANEL_H, parent=f"panel-{index}", kind="rect")
        add_rect(slide, accent, NAVY)
        boxes.append(accent)

        hb = Box(f"heading-{index}", px + ACCENT_W + 4, py + 4, PANEL_W - ACCENT_W - 8, 13,
                 parent=f"panel-{index}")
        add_text(slide, hb, [heading], size=SIZE_HEADING, bold=True, colour=NAVY,
                 space_after=0, pad=0)
        hb.font_sizes = (SIZE_HEADING,)
        boxes.append(hb)

        body_y = py + 18
        if formula is not None:
            body_y = add_formula(slide, formula, px, py, index, boxes) + 3

        body_h = PANEL_H - (body_y - py) - 4
        bb = Box(f"body-{index}", px + ACCENT_W + 4, body_y, PANEL_W - ACCENT_W - 8, body_h,
                 parent=f"panel-{index}")
        add_text(slide, bb, body, size=SIZE_BODY, colour=INK, space_after=7, pad=0)
        bb.font_sizes = (SIZE_BODY,)
        boxes.append(bb)

    # Footer
    frule = Box("footer-rule", MARGIN_MM, FOOTER_Y - 4, PAGE_W_MM - 2 * MARGIN_MM, 0.6, kind="rect")
    add_rect(slide, frule, RULE_GREY)
    boxes.append(frule)

    fb = Box("footer", MARGIN_MM, FOOTER_Y, PAGE_W_MM - 2 * MARGIN_MM, PAGE_H_MM - FOOTER_Y - MARGIN_MM)
    add_text(slide, fb, FOOTER, size=SIZE_FOOTER, colour=FOOTER_INK, space_after=3, pad=0)
    fb.font_sizes = (SIZE_FOOTER,)
    boxes.append(fb)

    return prs, boxes


# ---------------------------------------------------------------- validation
def mm_to_pt(mm: float) -> float:
    return mm * 72.0 / 25.4


def overlaps(a: Box, b: Box) -> bool:
    ax1, ay1, ax2, ay2 = a.rect
    bx1, by1, bx2, by2 = b.rect
    return min(ax2, bx2) - max(ax1, bx1) > 0.01 and min(ay2, by2) - max(ay1, by1) > 0.01


def validate(boxes: list[Box]) -> list[str]:
    problems: list[str] = []

    # 1. Overlap: only a shape inside its own parent container may overlap.
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if not overlaps(a, b):
                continue
            if a.parent == b.name or b.parent == a.name:
                continue
            problems.append(f"overlap: {a.name} <-> {b.name}")

    # 2. Pictures must fit inside their panel.
    for box in boxes:
        if box.kind != "image":
            continue
        panel = next((b for b in boxes if b.name == box.parent), None)
        if panel is None:
            problems.append(f"image {box.name} has no parent panel")
            continue
        right_limit = panel.x + panel.w - 4
        if box.x + box.w > right_limit:
            problems.append(f"image {box.name} is {box.x + box.w - right_limit:.1f} mm too wide")

    # 3. Font floors. Subtext boxes may use the subtext floor; body and heading
    #    boxes must clear the body floor.
    for box in boxes:
        for size in box.font_sizes:
            if size < MIN_SUBTEXT_PT:
                problems.append(f"font below {MIN_SUBTEXT_PT} pt: {box.name} at {size} pt")
            elif box.name.split("-")[0] in {"body", "heading"} and size < MIN_BODY_PT:
                problems.append(
                    f"body text below {MIN_BODY_PT} pt: {box.name} at {size} pt")

    return problems


def formula_effective_pt() -> float:
    """Point size the embedded formula actually prints at.

    The picture is rendered at a known source size and dpi, then scaled to
    FORMULA_H_MM on the page, so the printed size falls out of that ratio. The
    font gate cannot see inside a picture, so this is checked explicitly.
    """
    from PIL import Image

    _, h_px = Image.open(Path(__file__).resolve().parent / FORMULA_PNG).size
    rendered_pt = h_px * 72.0 / FORMULA_DPI
    return FORMULA_SRC_PT * mm_to_pt(FORMULA_H_MM) / rendered_pt


def estimate_overflow(box: Box, paragraphs: list[str], size: int) -> float:
    """Return estimated text height in mm for a wrapped box.

    Line height is taken as 1.25 x the font size, plus the 7 pt paragraph gap
    between paragraphs only (the last paragraph needs no trailing gap).
    """
    width_pt = mm_to_pt(box.w)
    per_line = max(1, int(width_pt / (0.52 * size)))
    total_pt = 0.0
    for text in paragraphs:
        lines = max(1, math.ceil(len(text) / per_line))
        total_pt += lines * size * 1.25
    total_pt += max(0, len(paragraphs) - 1) * 7
    return total_pt * 25.4 / 72.0


def check_overflow(box: Box, paragraphs, size) -> list[str]:
    est = estimate_overflow(box, paragraphs, size)
    if est > box.h:
        return [f"overflow: {box.name} needs ~{est:.0f} mm in {box.h:.0f} mm"]
    return []


def check_characters(texts: list[str]) -> list[str]:
    """Block non-ASCII punctuation and symbols; letters (Vietnamese) are allowed."""
    problems: list[str] = []
    for text in texts:
        for ch in text:
            if ord(ch) < 127:
                continue
            if unicodedata.category(ch).startswith("L"):
                continue
            problems.append(f"non-ASCII symbol {ch!r} (U+{ord(ch):04X}) in: {text[:40]}")
    return problems


def main() -> int:
    prs, boxes = build()

    problems: list[str] = []
    problems += validate(boxes)

    owners = {}
    for index, (_, body, _) in enumerate(PANELS):
        owners[f"body-{index}"] = body
    owners["footer"] = FOOTER
    owners["title"] = [TITLE]
    owners["subtitle"] = [SUBTITLE]
    owners["scope"] = [SCOPE]
    for index, (heading, _, _) in enumerate(PANELS):
        owners[f"heading-{index}"] = [heading]

    for box in boxes:
        text = owners.get(box.name)
        if text and box.font_sizes:
            problems += check_overflow(box, text, max(box.font_sizes))

    all_text = [TITLE, SUBTITLE, SCOPE] + FOOTER
    for heading, body, _ in PANELS:
        all_text += [heading] + body
    problems += check_characters(all_text)

    if problems:
        print(f"page: {PAGE_W_MM} x {PAGE_H_MM} mm")
        print(f"\nFAILED {len(problems)} check(s):")
        for p in problems:
            print("  -", p)
        return 1

    # Checked last because it reads the rendered picture off disk.
    eff = formula_effective_pt()
    print(f"page: {PAGE_W_MM} x {PAGE_H_MM} mm")
    print(f"panels: {PANEL_COLS} x {PANEL_ROWS}, each {PANEL_W:.1f} x {PANEL_H:.1f} mm")
    print(f"shapes: {len(boxes)}")
    print(f"formula printed at: {eff:.1f} pt (floor {MIN_BODY_PT} pt)")
    if eff < MIN_BODY_PT:
        print(f"\nFAILED 1 check:\n  - formula prints at {eff:.1f} pt, "
              f"below the {MIN_BODY_PT} pt body floor")
        return 1

    print("\nall checks passed: no overlaps, font floors met, no overflow, "
          "ASCII punctuation only")
    if "--check" not in sys.argv:
        out = Path(__file__).resolve().parent / "poster_a2.pptx"
        prs.save(out)
        print(f"wrote {out}")
        print("next: re-export the PDF and PNG, then run verify_render.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
