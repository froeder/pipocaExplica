"""Camada de compatibilidade para Cairo (cairocffi no Linux/Docker, pycairo no Windows)."""

from __future__ import annotations

try:
    import cairocffi as cairo  # type: ignore[import-untyped]

    CAIRO_BACKEND = "cairocffi"
except (ImportError, OSError):
    import cairo  # type: ignore[no-redef]

    CAIRO_BACKEND = "pycairo"


def hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    """Converte '#RRGGBB' em tupla (r, g, b) normalizada [0..1]."""
    h = hex_color.lstrip("#")
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
    )


def hex_to_rgba(hex_color: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    r, g, b = hex_to_rgb(hex_color)
    return (r, g, b, alpha)


def rounded_rect(
    ctx: cairo.Context,
    x: float,
    y: float,
    w: float,
    h: float,
    r: float,
) -> None:
    """Traça um retângulo com cantos arredondados sem preencher nem contornar."""
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    pi = 3.141592653589793
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -pi / 2.0, 0.0)
    ctx.arc(x + w - r, y + h - r, r, 0.0, pi / 2.0)
    ctx.arc(x + r, y + h - r, r, pi / 2.0, pi)
    ctx.arc(x + r, y + r, r, pi, 1.5 * pi)
    ctx.close_path()


from typing import NamedTuple


class TextExtents(NamedTuple):
    x_bearing: float
    y_bearing: float
    width: float
    height: float
    x_advance: float
    y_advance: float


def text_extents(ctx: cairo.Context, text: str) -> TextExtents:
    """Normaliza ctx.text_extents entre cairocffi (tupla) e pycairo (TextExtents)."""
    ext = ctx.text_extents(text)
    return TextExtents(*ext)


def surface_bytes(surface: cairo.ImageSurface) -> memoryview:
    """Retorna visão de bytes BGRA da ImageSurface sem cópia extra."""
    surface.flush()
    return memoryview(surface.get_data())


__all__ = [
    "CAIRO_BACKEND",
    "TextExtents",
    "cairo",
    "hex_to_rgb",
    "hex_to_rgba",
    "rounded_rect",
    "surface_bytes",
    "text_extents",
]
