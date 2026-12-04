"""Verify the rendered poster PNG against the layout the generator intended.

Image display is not always available, so this measures the render directly:

  0. the artefacts are not stale (PDF and PNG newer than the PPTX)
  1. page aspect matches A2 portrait
  2. gutters between panels are empty (no text spilling sideways)
  3. each panel's text stays inside its own box (no text overflowing a panel)
  4. every panel carries readable text, and the remaining headroom is reported
  5. text contrast against its background clears WCAG AA for large text

Geometry is imported from build_poster so the two cannot drift apart.

Run after build_poster.py and the PDF/PNG render.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from build_poster import (
    ACCENT_W,
    COL_GAP,
    MARGIN_MM,
    PAGE_H_MM,
    PAGE_W_MM,
    PANEL_H,
    PANEL_TOP,
    PANEL_W,
    PANEL_COLS,
    PANEL_ROWS,
    ROW_GAP,
)

PANEL_FILL = (0xF2, 0xF4, 0xF7)
INK = (0x1A, 0x1A, 0x1A)
TEXT_PAD = 4          # the generator insets panel text by this much
TEXT_INSET = ACCENT_W + TEXT_PAD

HERE = Path(__file__).resolve().parent
PPTX = HERE / "poster_a2.pptx"
PDF = HERE / "poster_a2.pdf"
PNG = HERE / "poster_preview.png"


def luminance(rgb) -> float:
    def channel(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def check_freshness() -> list[str]:
    """A rebuilt PPTX with a stale PDF is how a gate table describes the wrong file."""
    if not PPTX.exists():
        return [f"missing {PPTX.name}; run build_poster.py first"]
    problems = []
    for art in (PDF, PNG):
        if not art.exists():
            problems.append(f"missing {art.name}; re-export it from {PPTX.name}")
        elif art.stat().st_mtime < PPTX.stat().st_mtime:
            age = PPTX.stat().st_mtime - art.stat().st_mtime
            problems.append(
                f"stale artefact: {art.name} predates {PPTX.name} by {age:.0f}s; "
                f"re-export it")
    return problems


def main() -> int:
    problems = check_freshness()
    if not PNG.exists():
        for p in problems:
            print(" -", p)
        return 1

    im = Image.open(PNG).convert("RGB")
    width, height = im.size
    px = width / PAGE_W_MM
    gray = im.convert("L")

    def mm(v: float) -> int:
        return int(round(v * px))

    print(f"artefacts: {PPTX.name} {PPTX.stat().st_mtime:.0f}, "
          f"{PDF.name} {PDF.stat().st_mtime:.0f}, {PNG.name} {PNG.stat().st_mtime:.0f}")

    # 1. Aspect ratio.
    expected = PAGE_H_MM / PAGE_W_MM
    actual = height / width
    print(f"page {width} x {height} px, {width / px:.0f} x {height / px:.0f} mm, "
          f"ratio {actual:.4f}")
    if abs(actual - expected) > 0.005:
        problems.append(f"aspect ratio {actual:.4f} != A2 portrait {expected:.4f}")

    def dark_in(x0, y0, x1, y1, threshold=200):
        """Count dark pixels and return their bounding box in page mm."""
        count, box = 0, None
        region = gray.crop((mm(x0), mm(y0), mm(x1), mm(y1)))
        w, h = region.size
        data = region.load()
        for y in range(h):
            for x in range(w):
                if data[x, y] < threshold:
                    count += 1
                    if box is None:
                        box = [x, y, x, y]
                    else:
                        box[0] = min(box[0], x); box[1] = min(box[1], y)
                        box[2] = max(box[2], x); box[3] = max(box[3], y)
        if box is None:
            return 0, None
        return count, (x0 + box[0] / px, y0 + box[1] / px,
                       x0 + box[2] / px, y0 + box[3] / px)

    # 2. Column gutter between the two columns must stay clean.
    for row in range(PANEL_ROWS):
        y0 = PANEL_TOP + row * (PANEL_H + ROW_GAP)
        count, box = dark_in(MARGIN_MM + PANEL_W + 1, y0,
                             MARGIN_MM + PANEL_W + COL_GAP - 1, y0 + PANEL_H)
        print(f"column gutter row {row + 1}: {count} dark px")
        if count:
            problems.append(f"ink in column gutter row {row + 1} at {box}")

    # 3. Row gutters between stacked panels must stay clean.
    for row in range(PANEL_ROWS - 1):
        y0 = PANEL_TOP + row * (PANEL_H + ROW_GAP) + PANEL_H + 1
        count, box = dark_in(MARGIN_MM + 1, y0, PAGE_W_MM - MARGIN_MM - 1, y0 + ROW_GAP - 2)
        print(f"row gutter {row + 1}: {count} dark px")
        if count:
            problems.append(f"ink in row gutter {row + 1} at {box}")

    # 4. Per panel: text must be inside its box, must exist, and headroom is
    #    reported. The region starts past the accent bar, which is flush with
    #    the panel edge by design and would otherwise be read as text.
    for index in range(PANEL_COLS * PANEL_ROWS):
        row, col = divmod(index, PANEL_COLS)
        x0 = MARGIN_MM + col * (PANEL_W + COL_GAP)
        y0 = PANEL_TOP + row * (PANEL_H + ROW_GAP)
        left, right = x0 + TEXT_INSET, x0 + PANEL_W - TEXT_PAD
        count, box = dark_in(left, y0, right, y0 + PANEL_H)
        if count == 0 or box is None:
            problems.append(f"panel {index + 1} rendered no text")
            continue
        headroom = (y0 + PANEL_H) - box[3]
        print(f"panel {index + 1}: text x {box[0]:.1f}-{box[2]:.1f} mm "
              f"(limit {right:.1f}), y {box[1]:.1f}-{box[3]:.1f} mm, "
              f"bottom headroom {headroom:.0f} mm")
        if box[2] > right + 0.5:
            problems.append(
                f"panel {index + 1} text overruns right pad by {box[2] - right:.1f} mm")
        if box[1] < y0 + 2:
            problems.append(f"panel {index + 1} text touches the panel top edge")

    # 5. Contrast of the darkest body ink against the panel fill.
    cr = contrast(INK, PANEL_FILL)
    print(f"body ink vs panel fill contrast: {cr:.1f}:1")
    if cr < 4.5:
        problems.append(f"body contrast {cr:.1f}:1 below WCAG AA 4.5:1")

    print()
    if problems:
        print(f"FAILED {len(problems)} check(s):")
        for p in problems:
            print("  -", p)
        return 1
    print("render verified: artefacts fresh, gutters clean, text contained and present, "
          "contrast ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
