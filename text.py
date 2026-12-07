"""
text.py — Bottom-centered wrapped text rendering for active plan lines.

Style (hardcoded defaults, since JSON doesn't carry text styling):
  font  : DejaVu Sans (Bold)
  size  : int(canvas_width * 0.05)   → ~36 px @ 720 w
  color : white (#FFFFFF)
  pos   : horizontal center, block bottom at 88% of canvas height
  wrap  : max width = 85% of canvas width
  alpha : passed in (crossfade between entry/transition beats)

A soft shadow is drawn underneath so text stays legible on both
light (kiran sunburst) and dark (andhera) backgrounds.
"""

from __future__ import annotations

import logging
import textwrap
from typing import Optional

import cairo

log = logging.getLogger("text")

# ---- Style constants -------------------------------------------------------
FONT_FAMILY = "DejaVu Sans"
FONT_WEIGHT = cairo.FONT_WEIGHT_BOLD
FONT_SIZE_RATIO = 0.05          # font_px = W * this
WRAP_WIDTH_RATIO = 0.85         # max text block width = W * this
BLOCK_BOTTOM_RATIO = 0.88       # text baseline of last line ≈ H * this
LINE_SPACING_RATIO = 1.30       # line_h = font_size * this
TEXT_COLOR = (1.0, 1.0, 1.0)    # white
SHADOW_COLOR = (0.0, 0.0, 0.0)  # black
SHADOW_ALPHA_MULT = 0.55
SHADOW_OFFSET_PX = 2.0


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def draw_active_text(
    ctx: cairo.Context,
    text: str,
    canvas_w: int,
    canvas_h: int,
    alpha: float = 1.0,
) -> None:
    """Draw wrapped, centered text with the given opacity (0..1)."""
    if not text or alpha <= 0.01:
        return
    alpha = max(0.0, min(1.0, alpha))

    font_size = max(12, int(canvas_w * FONT_SIZE_RATIO))
    max_w = canvas_w * WRAP_WIDTH_RATIO

    # Set the toy font once — used for both wrap measurement & final draw
    ctx.select_font_face(FONT_FAMILY, cairo.FONT_SLANT_NORMAL, FONT_WEIGHT)
    ctx.set_font_size(font_size)

    lines = _wrap_to_width(ctx, text, max_w)
    if not lines:
        return

    line_h = font_size * LINE_SPACING_RATIO
    block_h = line_h * len(lines)
    block_bottom_y = canvas_h * BLOCK_BOTTOM_RATIO
    first_baseline_y = block_bottom_y - block_h + font_size  # approx baseline of line 1

    for i, line in enumerate(lines):
        ext = ctx.text_extents(line)
        # horizontal center: (W - advance) / 2 - x_bearing
        x = (canvas_w - ext.width) / 2.0 - ext.x_bearing
        y = first_baseline_y + i * line_h

        # shadow
        ctx.set_source_rgba(*SHADOW_COLOR, alpha * SHADOW_ALPHA_MULT)
        ctx.move_to(x + SHADOW_OFFSET_PX, y + SHADOW_OFFSET_PX)
        ctx.show_text(line)

        # main text
        ctx.set_source_rgba(*TEXT_COLOR, alpha)
        ctx.move_to(x, y)
        ctx.show_text(line)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------
def _wrap_to_width(
    ctx: cairo.Context,
    text: str,
    max_w: float,
) -> list[str]:
    """
    Greedy word-wrap based on real glyph advances (not char count).
    Falls back to char-break for single over-long words.
    """
    words = text.split()
    if not words:
        return []

    lines: list[str] = []
    current = words[0]
    if ctx.text_extents(current).width > max_w:
        # single very long word — hard-break by chars
        lines.extend(_hard_wrap(ctx, current, max_w))
        current = ""

    for word in words[1:]:
        candidate = (current + " " + word).strip() if current else word
        if ctx.text_extents(candidate).width <= max_w:
            current = candidate
        else:
            if current:
                lines.append(current)
            if ctx.text_extents(word).width > max_w:
                parts = _hard_wrap(ctx, word, max_w)
                lines.extend(parts[:-1])
                current = parts[-1]
            else:
                current = word

    if current:
        lines.append(current)
    return lines


def _hard_wrap(ctx: cairo.Context, word: str, max_w: float) -> list[str]:
    parts: list[str] = []
    buf = ""
    for ch in word:
        cand = buf + ch
        if ctx.text_extents(cand).width <= max_w or not buf:
            buf = cand
        else:
            parts.append(buf)
            buf = ch
    if buf:
        parts.append(buf)
    return parts


# Optional: programmatic wrap tuning (future-proof hook, unused now)
def configure(
    font_size_ratio: Optional[float] = None,
    wrap_width_ratio: Optional[float] = None,
    block_bottom_ratio: Optional[float] = None,
    line_spacing_ratio: Optional[float] = None,
) -> None:
    """Override module defaults at runtime (kept for future flexibility)."""
    global FONT_SIZE_RATIO, WRAP_WIDTH_RATIO, BLOCK_BOTTOM_RATIO, LINE_SPACING_RATIO
    if font_size_ratio is not None:
        FONT_SIZE_RATIO = float(font_size_ratio)
    if wrap_width_ratio is not None:
        WRAP_WIDTH_RATIO = float(wrap_width_ratio)
    if block_bottom_ratio is not None:
        BLOCK_BOTTOM_RATIO = float(block_bottom_ratio)
    if line_spacing_ratio is not None:
        LINE_SPACING_RATIO = float(line_spacing_ratio)
