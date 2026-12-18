"""
text.py — Bottom-centered wrapped text rendering for active plan lines.
Uses Pango (PangoCairo) so Hindi (Devanagari) and Odia text shapes correctly.

Style (hardcoded defaults, since JSON doesn't carry text styling):
  font  : Noto Sans Devanagari / Noto Sans Oriya / DejaVu Sans (Bold)
          (Pango picks the right face per glyph from the family list)
  size  : int(canvas_width * 0.05)   -> ~36 px @ 720 w
  color : white (#FFFFFF)
  pos   : horizontal center, block bottom at 88% of canvas height
  wrap  : max width = 85% of canvas width (Pango word wrap, char fallback)
  alpha : passed in (crossfade between entry/transition beats)

A soft shadow is drawn underneath so text stays legible on both
light (kiran sunburst) and dark (andhera) backgrounds.

Public API is unchanged: draw_active_text(ctx, text, canvas_w, canvas_h, alpha)
"""

from __future__ import annotations

import logging
from typing import Optional

import cairo  # must be imported before PangoCairo (foreign struct support)
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

log = logging.getLogger("text")

# ---- Style constants -------------------------------------------------------
# Comma list = fallback order. Latin text falls to DejaVu Sans.
FONT_FAMILY = "Noto Sans Devanagari, Noto Sans Oriya, DejaVu Sans"
FONT_SIZE_RATIO = 0.05          # font_px = W * this
WRAP_WIDTH_RATIO = 0.85         # max text block width = W * this
BLOCK_BOTTOM_RATIO = 0.88       # bottom edge of text block ~ H * this
LINE_SPACING_RATIO = 1.10       # Pango proportional line spacing (1.0 = natural)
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
    text = " ".join(text.split())  # collapse whitespace/newlines like before
    if not text:
        return
    alpha = max(0.0, min(1.0, alpha))

    font_size = max(12, int(canvas_w * FONT_SIZE_RATIO))
    max_w = canvas_w * WRAP_WIDTH_RATIO

    layout = PangoCairo.create_layout(ctx)
    desc = Pango.FontDescription()
    desc.set_family(FONT_FAMILY)
    desc.set_weight(Pango.Weight.BOLD)
    desc.set_absolute_size(font_size * Pango.SCALE)  # size in pixels
    layout.set_font_description(desc)
    layout.set_width(int(max_w * Pango.SCALE))
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_alignment(Pango.Alignment.CENTER)
    layout.set_line_spacing(LINE_SPACING_RATIO)
    layout.set_text(text, -1)

    _, block_h = layout.get_pixel_size()
    x0 = (canvas_w - max_w) / 2.0                 # layout box left edge
    y0 = canvas_h * BLOCK_BOTTOM_RATIO - block_h  # block top edge

    ctx.save()
    try:
        # shadow
        ctx.set_source_rgba(*SHADOW_COLOR, alpha * SHADOW_ALPHA_MULT)
        ctx.move_to(x0 + SHADOW_OFFSET_PX, y0 + SHADOW_OFFSET_PX)
        PangoCairo.show_layout(ctx, layout)

        # main text
        ctx.set_source_rgba(*TEXT_COLOR, alpha)
        ctx.move_to(x0, y0)
        PangoCairo.show_layout(ctx, layout)
    finally:
        ctx.restore()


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
