"""
shapes.py — Cairo shape rendering.

Supports shapes: rect, rounded_rect, circle, gradient_circle, ellipse,
                 triangle, path
Fill types    : solid, linear (angle), radial
Per-layer     : alpha, rotation (deg, center pivot), scale

All coordinates arrive normalized 0..1; this module converts to pixels.
"""

from __future__ import annotations

import logging
import math
from typing import Any

import cairo

log = logging.getLogger("shapes")


# ---------------------------------------------------------------------------
# Color utility (also imported by renderer.py)
# ---------------------------------------------------------------------------
def hex_to_rgb(hex_str: str) -> tuple[float, float, float]:
    """Convert '#RRGGBB' or '#RGB' → (r, g, b) with each component in 0..1."""
    if not hex_str:
        return (0.0, 0.0, 0.0)
    s = hex_str.lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        log.warning("Invalid hex color '%s' — using black", hex_str)
        return (0.0, 0.0, 0.0)
    return (
        int(s[0:2], 16) / 255.0,
        int(s[2:4], 16) / 255.0,
        int(s[4:6], 16) / 255.0,
    )


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------
def draw_shape(
    ctx: cairo.Context,
    layer: dict[str, Any],
    canvas_w: int,
    canvas_h: int,
) -> None:
    """Draw one layer (shape + fill) onto ctx."""
    shape = layer.get("shape", "")
    if not shape:
        log.debug("Layer %s has no shape — skipped", layer.get("id"))
        return

    x_frac = float(layer.get("x", 0.5))
    y_frac = float(layer.get("y", 0.5))
    size = float(layer.get("size", 0.1))
    rotation = float(layer.get("rotation", 0.0))
    scale = float(layer.get("scale", 1.0))

    pivot_x = x_frac * canvas_w
    pivot_y = y_frac * canvas_h

    bw, bh = _shape_bounds(shape, layer, canvas_w, canvas_h, size)
    if bw <= 0 or bh <= 0:
        log.debug("Layer %s (%s) has zero bounds — skipped", layer.get("id"), shape)
        return

    ctx.save()
    ctx.translate(pivot_x, pivot_y)
    if rotation:
        ctx.rotate(math.radians(rotation))
    if scale != 1.0:
        ctx.scale(scale, scale)

    _build_path(ctx, shape, layer, canvas_w, canvas_h, pivot_x, pivot_y, bw, bh)
    _set_source(ctx, layer, bw, bh)
    ctx.fill()
    ctx.restore()


# ---------------------------------------------------------------------------
# Bounding box per shape (in pixels)
# ---------------------------------------------------------------------------
def _shape_bounds(
    shape: str,
    layer: dict[str, Any],
    W: int,
    H: int,
    size: float,
) -> tuple[float, float]:
    if shape in ("rect", "rounded_rect"):
        return size * W, size * H
    if shape in ("circle", "gradient_circle"):
        d = 2.0 * size * min(W, H)
        return d, d
    if shape == "ellipse":
        return size * W, size * H
    if shape == "triangle":
        return size * W, size * W * 1.4
    if shape == "path":
        points = layer.get("points", [])
        if not points:
            return 0.0, 0.0
        xs = [p[0] * W for p in points]
        ys = [p[1] * H for p in points]
        return max(xs) - min(xs), max(ys) - min(ys)
    return 0.0, 0.0


# ---------------------------------------------------------------------------
# Path builders (all in user space: origin = pivot, centered)
# ---------------------------------------------------------------------------
def _build_path(
    ctx: cairo.Context,
    shape: str,
    layer: dict[str, Any],
    W: int,
    H: int,
    pivot_x: float,
    pivot_y: float,
    bw: float,
    bh: float,
) -> None:
    if shape == "rect":
        ctx.rectangle(-bw / 2, -bh / 2, bw, bh)

    elif shape == "rounded_rect":
        _rounded_rect_path(ctx, -bw / 2, -bh / 2, bw, bh, min(bw, bh) * 0.2)

    elif shape in ("circle", "gradient_circle"):
        ctx.arc(0, 0, bw / 2, 0, 2 * math.pi)

    elif shape == "ellipse":
        _ellipse_path(ctx, 0, 0, bw / 2, bh / 2)

    elif shape == "triangle":
        ctx.move_to(0, -bh / 2)          # apex (top)
        ctx.line_to(-bw / 2, bh / 2)     # bottom-left
        ctx.line_to(bw / 2, bh / 2)      # bottom-right
        ctx.close_path()

    elif shape == "path":
        points = layer.get("points", [])
        if not points:
            return
        for i, (px_frac, py_frac) in enumerate(points):
            ax = px_frac * W - pivot_x
            ay = py_frac * H - pivot_y
            if i == 0:
                ctx.move_to(ax, ay)
            else:
                ctx.line_to(ax, ay)
        ctx.close_path()

    else:
        raise ValueError(f"Unknown shape: {shape}")


def _rounded_rect_path(
    ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float
) -> None:
    r = min(r, w / 2, h / 2)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def _ellipse_path(
    ctx: cairo.Context, cx: float, cy: float, rx: float, ry: float
) -> None:
    """Bezier-approximated ellipse (CTM-independent, no arc-scale quirks)."""
    k = 0.5522847498307936
    ctx.move_to(cx - rx, cy)
    ctx.curve_to(cx - rx, cy - ry * k, cx - rx * k, cy - ry, cx, cy - ry)
    ctx.curve_to(cx + rx * k, cy - ry, cx + rx, cy - ry * k, cx + rx, cy)
    ctx.curve_to(cx + rx, cy + ry * k, cx + rx * k, cy + ry, cx, cy + ry)
    ctx.curve_to(cx - rx * k, cy + ry, cx - rx, cy + ry * k, cx - rx, cy)
    ctx.close_path()


# ---------------------------------------------------------------------------
# Fill source — layer alpha baked into the pattern
# ---------------------------------------------------------------------------
def _set_source(ctx: cairo.Context, layer: dict[str, Any], bw: float, bh: float) -> None:
    fill = layer.get("fill", {}) or {}
    ftype = fill.get("type", "solid")
    alpha = max(0.0, min(1.0, float(layer.get("alpha", 1.0))))

    if ftype == "linear":
        colors = fill.get("colors") or ["#FFFFFF", "#000000"]
        c0 = hex_to_rgb(colors[0])
        c1 = hex_to_rgb(colors[1]) if len(colors) > 1 else c0
        ar = math.radians(float(fill.get("angle", 180.0)))
        half = max(bw, bh) / 2.0
        dx = math.cos(ar) * half
        dy = math.sin(ar) * half
        pat = cairo.LinearGradient(-dx, -dy, dx, dy)
        pat.add_color_stop_rgba(0.0, *c0, alpha)
        pat.add_color_stop_rgba(1.0, *c1, alpha)
        ctx.set_source(pat)
        return

    if ftype == "radial":
        colors = fill.get("colors") or ["#FFFFFF", "#000000"]
        c0 = hex_to_rgb(colors[0])
        c1 = hex_to_rgb(colors[1]) if len(colors) > 1 else c0
        radius = max(bw, bh) / 2.0
        pat = cairo.RadialGradient(0, 0, 0, 0, 0, radius)
        pat.add_color_stop_rgba(0.0, *c0, alpha)
        pat.add_color_stop_rgba(1.0, *c1, alpha)
        ctx.set_source(pat)
        return

    # solid / fallback
    color = fill.get("color") or layer.get("color") or "#FFFFFF"
    r, g, b = hex_to_rgb(color)
    ctx.set_source_rgba(r, g, b, alpha)
