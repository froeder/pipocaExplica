"""Parser e renderizador vetorial de SVG seguro sobre Cairo (sem dependências externas)."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from typing import Any

from pipoca.render.cairo_compat import cairo, rounded_rect

_DRAWABLE_TAGS = frozenset({"path", "circle", "ellipse", "rect", "line", "polygon", "polyline"})
_FORBIDDEN_TAGS = frozenset({"script", "foreignobject", "image", "iframe", "object", "embed", "style"})

_NAMED_COLORS: dict[str, tuple[float, float, float]] = {
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
    "red": (0.92, 0.25, 0.25),
    "green": (0.20, 0.72, 0.42),
    "blue": (0.24, 0.52, 0.96),
    "yellow": (0.96, 0.80, 0.22),
    "orange": (0.96, 0.55, 0.18),
    "purple": (0.58, 0.36, 0.88),
    "pink": (0.96, 0.56, 0.72),
    "cyan": (0.25, 0.82, 0.91),
    "gray": (0.55, 0.58, 0.64),
    "grey": (0.55, 0.58, 0.64),
    "silver": (0.78, 0.80, 0.84),
    "gold": (0.96, 0.77, 0.26),
    "brown": (0.52, 0.32, 0.18),
    "navy": (0.10, 0.15, 0.35),
    "teal": (0.16, 0.64, 0.64),
    "lime": (0.52, 0.86, 0.28),
    "magenta": (0.88, 0.28, 0.76),
    "coral": (0.98, 0.48, 0.38),
}

_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH_TOKEN_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TRANSFORM_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")


def _local_tag(tag: str) -> str:
    if "}" in tag:
        tag = tag.rsplit("}", 1)[1]
    return tag.lower()


def _parse_float(raw: str | None, default: float = 0.0) -> float:
    if not raw:
        return default
    m = _NUM_RE.search(raw)
    return float(m.group(0)) if m else default


def _parse_color(raw: str | None) -> tuple[float, float, float, float] | None:
    if not raw:
        return None
    s = raw.strip().lower()
    if s in ("none", "transparent") or s.startswith("url("):
        return None
    if s in _NAMED_COLORS:
        r, g, b = _NAMED_COLORS[s]
        return (r, g, b, 1.0)
    if s.startswith("#"):
        h = s[1:]
        try:
            if len(h) == 3:
                return (
                    int(h[0] * 2, 16) / 255.0,
                    int(h[1] * 2, 16) / 255.0,
                    int(h[2] * 2, 16) / 255.0,
                    1.0,
                )
            if len(h) == 6:
                return (
                    int(h[0:2], 16) / 255.0,
                    int(h[2:4], 16) / 255.0,
                    int(h[4:6], 16) / 255.0,
                    1.0,
                )
            if len(h) == 8:
                return (
                    int(h[0:2], 16) / 255.0,
                    int(h[2:4], 16) / 255.0,
                    int(h[4:6], 16) / 255.0,
                    int(h[6:8], 16) / 255.0,
                )
        except ValueError:
            return None
    if s.startswith("rgb"):
        nums = [float(x) for x in _NUM_RE.findall(s)]
        if len(nums) >= 3:
            r, g, b = nums[0] / 255.0, nums[1] / 255.0, nums[2] / 255.0
            a = nums[3] if len(nums) >= 4 else 1.0
            return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)), max(0.0, min(1.0, a)))
    return None


def _merged_attrs(elem: ET.Element) -> dict[str, str]:
    attrs = {k.lower(): v for k, v in elem.attrib.items() if not k.lower().startswith("on")}
    style = attrs.get("style", "")
    if style:
        for part in style.split(";"):
            if ":" in part:
                k, v = part.split(":", 1)
                k = k.strip().lower()
                if k and k not in attrs:
                    attrs[k] = v.strip()
    return attrs


def validar_svg(svg_text: str) -> str:
    """Valida e sanitiza um trecho SVG, retornando XML seguro ou levantando ValueError."""
    raw = (svg_text or "").strip()
    if not raw:
        raise ValueError("SVG vazio.")
    # Remove cercas de markdown caso o modelo inclua ```svg ... ```
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    start = raw.find("<svg")
    end = raw.rfind("</svg>")
    if start < 0 or end < 0:
        raise ValueError("Trecho não contém tag <svg>...</svg>.")
    raw = raw[start : end + 6]

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"XML SVG inválido: {exc}") from exc

    if _local_tag(root.tag) != "svg":
        raise ValueError("Elemento raiz precisa ser <svg>.")

    drawable = 0
    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag in _FORBIDDEN_TAGS:
            raise ValueError(f"Tag SVG proibida: <{tag}>.")
        for k in list(elem.attrib):
            if k.lower().startswith("on") or "javascript:" in str(elem.attrib[k]).lower():
                del elem.attrib[k]
        if tag in _DRAWABLE_TAGS:
            drawable += 1

    if drawable == 0:
        raise ValueError("SVG não contém nenhuma forma desenhável.")
    return raw


@lru_cache(maxsize=128)
def _parse_cached(svg_text: str) -> tuple[ET.Element, tuple[float, float, float, float]] | None:
    try:
        clean = validar_svg(svg_text)
        root = ET.fromstring(clean)
    except (ValueError, ET.ParseError):
        return None

    vb_raw = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if vb_raw:
        nums = [float(x) for x in _NUM_RE.findall(vb_raw)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return root, (nums[0], nums[1], nums[2], nums[3])
    w = _parse_float(root.attrib.get("width"), 200.0)
    h = _parse_float(root.attrib.get("height"), 200.0)
    return root, (0.0, 0.0, max(1.0, w), max(1.0, h))


def _apply_transform(ctx: cairo.Context, transform: str | None) -> None:
    if not transform:
        return
    for name, args_str in _TRANSFORM_RE.findall(transform):
        nums = [float(x) for x in _NUM_RE.findall(args_str)]
        fn = name.lower()
        if fn == "translate" and len(nums) >= 1:
            ctx.translate(nums[0], nums[1] if len(nums) >= 2 else 0.0)
        elif fn == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            ctx.scale(sx, sy)
        elif fn == "rotate" and len(nums) >= 1:
            ang = math.radians(nums[0])
            if len(nums) >= 3:
                ctx.translate(nums[1], nums[2])
                ctx.rotate(ang)
                ctx.translate(-nums[1], -nums[2])
            else:
                ctx.rotate(ang)
        elif fn == "matrix" and len(nums) == 6:
            ctx.transform(cairo.Matrix(*nums))


def _svg_arc_to_cairo(
    ctx: cairo.Context,
    x1: float,
    y1: float,
    rx: float,
    ry: float,
    phi_deg: float,
    large_arc: int,
    sweep: int,
    x2: float,
    y2: float,
) -> None:
    if rx == 0.0 or ry == 0.0 or (x1 == x2 and y1 == y2):
        ctx.line_to(x2, y2)
        return
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)

    dx2 = (x1 - x2) / 2.0
    dy2 = (y1 - y2) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        scale = math.sqrt(lam)
        rx *= scale
        ry *= scale

    num = max(0.0, rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p)
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    factor = math.sqrt(num / den) if den > 1e-12 else 0.0
    if large_arc == sweep:
        factor = -factor
    cxp = factor * (rx * y1p / ry)
    cyp = factor * (-ry * x1p / rx)

    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    def _angle(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        mag = math.hypot(ux, uy) * math.hypot(vx, vy)
        ang = math.acos(max(-1.0, min(1.0, dot / mag))) if mag > 1e-12 else 0.0
        return -ang if (ux * vy - uy * vx) < 0 else ang

    theta1 = _angle(1.0, 0.0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dtheta = _angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if sweep == 0 and dtheta > 0:
        dtheta -= math.tau
    elif sweep == 1 and dtheta < 0:
        dtheta += math.tau

    ctx.save()
    ctx.translate(cx, cy)
    ctx.rotate(phi)
    ctx.scale(rx, ry)
    if dtheta >= 0:
        ctx.arc(0.0, 0.0, 1.0, theta1, theta1 + dtheta)
    else:
        ctx.arc_negative(0.0, 0.0, 1.0, theta1, theta1 + dtheta)
    ctx.restore()


def _trace_path(ctx: cairo.Context, d: str) -> None:
    tokens = _PATH_TOKEN_RE.findall(d or "")
    idx = 0
    n = len(tokens)
    cx = cy = sx = sy = 0.0
    last_ctrl_x = last_ctrl_y = 0.0
    last_cmd = ""
    cmd = ""

    def _is_cmd(tok: str) -> bool:
        return len(tok) == 1 and tok.isalpha()

    def _next_num() -> float:
        nonlocal idx
        val = float(tokens[idx])
        idx += 1
        return val

    while idx < n:
        if _is_cmd(tokens[idx]):
            cmd = tokens[idx]
            idx += 1
        elif not cmd:
            break

        if cmd in ("Z", "z"):
            ctx.close_path()
            cx, cy = sx, sy
            last_cmd = cmd
            continue

        if cmd in ("M", "m"):
            x, y = _next_num(), _next_num()
            if cmd == "m":
                x += cx
                y += cy
            ctx.move_to(x, y)
            cx = sx = x
            cy = sy = y
            last_cmd = cmd
            cmd = "L" if cmd == "M" else "l"
        elif cmd in ("L", "l"):
            x, y = _next_num(), _next_num()
            if cmd == "l":
                x += cx
                y += cy
            ctx.line_to(x, y)
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("H", "h"):
            x = _next_num()
            if cmd == "h":
                x += cx
            ctx.line_to(x, cy)
            cx = x
            last_cmd = cmd
        elif cmd in ("V", "v"):
            y = _next_num()
            if cmd == "v":
                y += cy
            ctx.line_to(cx, y)
            cy = y
            last_cmd = cmd
        elif cmd in ("C", "c"):
            x1, y1, x2, y2, x, y = (_next_num() for _ in range(6))
            if cmd == "c":
                x1 += cx; y1 += cy; x2 += cx; y2 += cy; x += cx; y += cy
            ctx.curve_to(x1, y1, x2, y2, x, y)
            last_ctrl_x, last_ctrl_y = x2, y2
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("S", "s"):
            x2, y2, x, y = (_next_num() for _ in range(4))
            if cmd == "s":
                x2 += cx; y2 += cy; x += cx; y += cy
            if last_cmd in ("C", "c", "S", "s"):
                x1, y1 = 2 * cx - last_ctrl_x, 2 * cy - last_ctrl_y
            else:
                x1, y1 = cx, cy
            ctx.curve_to(x1, y1, x2, y2, x, y)
            last_ctrl_x, last_ctrl_y = x2, y2
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("Q", "q"):
            qx, qy, x, y = (_next_num() for _ in range(4))
            if cmd == "q":
                qx += cx; qy += cy; x += cx; y += cy
            c1x = cx + (2.0 / 3.0) * (qx - cx)
            c1y = cy + (2.0 / 3.0) * (qy - cy)
            c2x = x + (2.0 / 3.0) * (qx - x)
            c2y = y + (2.0 / 3.0) * (qy - y)
            ctx.curve_to(c1x, c1y, c2x, c2y, x, y)
            last_ctrl_x, last_ctrl_y = qx, qy
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("T", "t"):
            x, y = _next_num(), _next_num()
            if cmd == "t":
                x += cx; y += cy
            if last_cmd in ("Q", "q", "T", "t"):
                qx, qy = 2 * cx - last_ctrl_x, 2 * cy - last_ctrl_y
            else:
                qx, qy = cx, cy
            c1x = cx + (2.0 / 3.0) * (qx - cx)
            c1y = cy + (2.0 / 3.0) * (qy - cy)
            c2x = x + (2.0 / 3.0) * (qx - x)
            c2y = y + (2.0 / 3.0) * (qy - y)
            ctx.curve_to(c1x, c1y, c2x, c2y, x, y)
            last_ctrl_x, last_ctrl_y = qx, qy
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("A", "a"):
            rx, ry, rot, large_arc, sweep, x, y = (_next_num() for _ in range(7))
            if cmd == "a":
                x += cx; y += cy
            _svg_arc_to_cairo(ctx, cx, cy, rx, ry, rot, int(large_arc), int(sweep), x, y)
            cx, cy = x, y
            last_cmd = cmd
        else:
            break


def _paint(ctx: cairo.Context, style: dict[str, Any]) -> None:
    opacity = style["opacity"]
    fill = style["fill"]
    stroke = style["stroke"]
    has_fill = fill is not None
    has_stroke = stroke is not None and style["stroke_width"] > 0

    if has_fill:
        r, g, b, a = fill
        ctx.set_source_rgba(r, g, b, a * style["fill_opacity"] * opacity)
        if has_stroke:
            ctx.fill_preserve()
        else:
            ctx.fill()

    if has_stroke:
        r, g, b, a = stroke
        ctx.set_source_rgba(r, g, b, a * style["stroke_opacity"] * opacity)
        ctx.set_line_width(style["stroke_width"])
        ctx.set_line_cap(style["line_cap"])
        ctx.set_line_join(style["line_join"])
        ctx.stroke()
    elif not has_fill:
        ctx.new_path()


def _inherit_style(parent: dict[str, Any], attrs: dict[str, str]) -> dict[str, Any]:
    st = dict(parent)
    if "opacity" in attrs:
        st["opacity"] = max(0.0, min(1.0, parent["opacity"] * _parse_float(attrs["opacity"], 1.0)))
    if "fill" in attrs:
        st["fill"] = _parse_color(attrs["fill"])
    if "fill-opacity" in attrs:
        st["fill_opacity"] = max(0.0, min(1.0, _parse_float(attrs["fill-opacity"], 1.0)))
    if "stroke" in attrs:
        st["stroke"] = _parse_color(attrs["stroke"])
    if "stroke-opacity" in attrs:
        st["stroke_opacity"] = max(0.0, min(1.0, _parse_float(attrs["stroke-opacity"], 1.0)))
    if "stroke-width" in attrs:
        st["stroke_width"] = max(0.0, _parse_float(attrs["stroke-width"], 2.0))
    if "stroke-linecap" in attrs:
        cap = attrs["stroke-linecap"].strip().lower()
        st["line_cap"] = {
            "round": cairo.LINE_CAP_ROUND,
            "square": cairo.LINE_CAP_SQUARE,
        }.get(cap, cairo.LINE_CAP_BUTT)
    if "stroke-linejoin" in attrs:
        join = attrs["stroke-linejoin"].strip().lower()
        st["line_join"] = {
            "round": cairo.LINE_JOIN_ROUND,
            "bevel": cairo.LINE_JOIN_BEVEL,
        }.get(join, cairo.LINE_JOIN_MITER)
    return st


def _render_element(ctx: cairo.Context, elem: ET.Element, parent_style: dict[str, Any]) -> None:
    tag = _local_tag(elem.tag)
    if tag in _FORBIDDEN_TAGS or tag in ("defs", "title", "desc", "metadata", "text"):
        return

    attrs = _merged_attrs(elem)
    style = _inherit_style(parent_style, attrs)

    ctx.save()
    _apply_transform(ctx, attrs.get("transform"))

    if tag in ("svg", "g"):
        for child in elem:
            _render_element(ctx, child, style)
    elif tag == "circle":
        r = _parse_float(attrs.get("r"), 0.0)
        if r > 0:
            ctx.arc(_parse_float(attrs.get("cx")), _parse_float(attrs.get("cy")), r, 0.0, math.tau)
            _paint(ctx, style)
    elif tag == "ellipse":
        rx = _parse_float(attrs.get("rx"), 0.0)
        ry = _parse_float(attrs.get("ry"), 0.0)
        if rx > 0 and ry > 0:
            ctx.save()
            ctx.translate(_parse_float(attrs.get("cx")), _parse_float(attrs.get("cy")))
            ctx.scale(rx, ry)
            ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
            ctx.restore()
            _paint(ctx, style)
    elif tag == "rect":
        w = _parse_float(attrs.get("width"), 0.0)
        h = _parse_float(attrs.get("height"), 0.0)
        if w > 0 and h > 0:
            x = _parse_float(attrs.get("x"))
            y = _parse_float(attrs.get("y"))
            rx = _parse_float(attrs.get("rx") or attrs.get("ry"), 0.0)
            if rx > 0:
                rounded_rect(ctx, x, y, w, h, rx)
            else:
                ctx.rectangle(x, y, w, h)
            _paint(ctx, style)
    elif tag == "line":
        ctx.move_to(_parse_float(attrs.get("x1")), _parse_float(attrs.get("y1")))
        ctx.line_to(_parse_float(attrs.get("x2")), _parse_float(attrs.get("y2")))
        st_line = dict(style, fill=None)
        _paint(ctx, st_line)
    elif tag in ("polygon", "polyline"):
        nums = [float(x) for x in _NUM_RE.findall(attrs.get("points", ""))]
        if len(nums) >= 4:
            ctx.move_to(nums[0], nums[1])
            for i in range(2, len(nums) - 1, 2):
                ctx.line_to(nums[i], nums[i + 1])
            if tag == "polygon":
                ctx.close_path()
            _paint(ctx, style)
    elif tag == "path":
        d = attrs.get("d", "")
        if d:
            try:
                _trace_path(ctx, d)
                _paint(ctx, style)
            except (ValueError, IndexError):
                ctx.new_path()

    ctx.restore()


def desenhar_svg(ctx: cairo.Context, svg_text: str, tamanho: float = 190.0) -> bool:
    """Desenha um SVG centralizado em (0, 0) escalado para `tamanho` px. Retorna True se desenhou."""
    parsed = _parse_cached(svg_text)
    if parsed is None:
        return False
    root, (vx, vy, vw, vh) = parsed
    scale = tamanho / max(vw, vh)

    default_style: dict[str, Any] = {
        "opacity": 1.0,
        "fill": (0.96, 0.77, 0.26, 1.0),
        "fill_opacity": 1.0,
        "stroke": None,
        "stroke_opacity": 1.0,
        "stroke_width": 2.0,
        "line_cap": cairo.LINE_CAP_ROUND,
        "line_join": cairo.LINE_JOIN_ROUND,
    }

    ctx.save()
    ctx.scale(scale, scale)
    ctx.translate(-(vx + vw / 2.0), -(vy + vh / 2.0))
    try:
        _render_element(ctx, root, default_style)
    except Exception:
        ctx.restore()
        return False
    ctx.restore()
    return True


__all__ = ["desenhar_svg", "validar_svg"]
