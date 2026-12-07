"""
renderer.py — Cairo surface creation & per-frame draw orchestration.

Responsibilities:
  * Create a reusable ARGB32 Cairo surface for the canvas size.
  * For each frame: clear background → draw layers (z-order as given) →
    draw active text entries with beat-based alpha (crossfade aware).

Shape geometry & fill styling live in shapes.py.
Text wrapping & rendering live in text.py.
"""

from __future__ import annotations

import logging
from typing import Any

import cairo

from shapes import draw_shape, hex_to_rgb
from text import draw_active_text

log = logging.getLogger("renderer")


# --------------------------------------------------------------------------
# Surface
# --------------------------------------------------------------------------
def make_surface(width: int, height: int) -> cairo.ImageSurface:
    """Create a reusable ARGB32 image surface for the whole video run."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid surface size: {width}x{height}")
    log.debug("Creating ARGB32 surface %dx%d", width, height)
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)


# --------------------------------------------------------------------------
# Per-frame rendering
# --------------------------------------------------------------------------
def render_frame(
    surface: cairo.ImageSurface,
    frame_obj: dict[str, Any],
    lines_map: dict[int, str],
    world: dict[str, Any],
) -> None:
    """
    Draw a single frame onto `surface`.

    Order:
      1. Clear with world.palette.background
      2. Draw each layer in the JSON array order (already z-sorted 0..7)
      3. Draw each active text entry on top with crossfade alpha
    """
    width = surface.get_width()
    height = surface.get_height()
    ctx = cairo.Context(surface)

    _clear_canvas(ctx, width, height, world)

    # ---- Layers ------------------------------------------------------
    for layer in frame_obj.get("layers", []):
        try:
            draw_shape(ctx, layer, width, height)
        except Exception:
            log.exception(
                "Shape draw failed — id=%s shape=%s",
                layer.get("id"),
                layer.get("shape"),
            )
            raise

    # ---- Active text (0, 1, or 2 entries during crossfade) -----------
    for entry in frame_obj.get("active", []):
        line_no = entry.get("line")
        text = lines_map.get(line_no)
        if not text:
            log.debug("No text for line=%s (frame skipped)", line_no)
            continue

        alpha = _beat_alpha(entry.get("beat", "action"),
                            float(entry.get("p_beat", 1.0)))
        if alpha <= 0.01:
            continue  # invisible — skip cost

        draw_active_text(ctx, text, width, height, alpha=alpha)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _clear_canvas(
    ctx: cairo.Context,
    width: int,
    height: int,
    world: dict[str, Any],
) -> None:
    """Fill the entire canvas with world.palette.background (opaque)."""
    palette = (world or {}).get("palette", {})
    bg = palette.get("background", "#000000")
    r, g, b = hex_to_rgb(bg)
    ctx.set_source_rgba(r, g, b, 1.0)
    ctx.rectangle(0, 0, width, height)
    ctx.fill()
    ctx.set_operator(cairo.OPERATOR_OVER)  # reset after fill


def _beat_alpha(beat: str, p_beat: float) -> float:
    """
    Map (beat, progress) → text opacity 0..1.

      entry      : 0.0 → 1.0   (fade in)
      action     : 1.0         (fully visible)
      transition : 1.0 → 0.0   (fade out)
    """
    p_beat = max(0.0, min(1.0, p_beat))
    if beat == "entry":
        return p_beat
    if beat == "transition":
        return 1.0 - p_beat
    return 1.0  # "action" and any unknown beat → fully visible
