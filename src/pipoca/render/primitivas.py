"""Primitivas gráficas ilustradas, figurantes genéricos, tipografia animada e zonas seguras."""

from __future__ import annotations

import math
from typing import Callable

from pipoca.render.cairo_compat import cairo, hex_to_rgb, hex_to_rgba, rounded_rect, text_extents
from pipoca.render.easing import clamp, ease_out_back, ease_out_cubic, lerp, pop_scale
from pipoca.schema.roteiro import (
    Figurante,
    FigurantePapel,
    ObjetoCena,
    ObjetoTipo,
    PalavraTempo,
)

# Faixas oficiais do layout 1080x1920
ZONA_TOPO = (150, 450)
ZONA_PALCO = (450, 950)
ZONA_LEGENDA = (1000, 1150)
ZONA_PIPOCA = (1150, 1900)

COR_AMARELO = "#F5C542"
COR_CIANO = "#3FD0E8"
COR_ROSA = "#F49AB8"
COR_BRANCO = "#FFFFFF"
COR_PRETO = "#0B0D12"


# ---------------------------------------------------------------------------
# Helpers de desenho vetorial
# ---------------------------------------------------------------------------


def _draw_heart_path(ctx: cairo.Context, size: float) -> None:
    ctx.new_path()
    ctx.move_to(0.0, size * 0.35)
    ctx.curve_to(-size * 0.1, -size * 0.25, -size * 0.95, -size * 0.15, -size * 0.85, size * 0.45)
    ctx.curve_to(-size * 0.78, size * 0.95, -size * 0.2, size * 1.15, 0.0, size * 1.38)
    ctx.curve_to(size * 0.2, size * 1.15, size * 0.78, size * 0.95, size * 0.85, size * 0.45)
    ctx.curve_to(size * 0.95, -size * 0.15, size * 0.1, -size * 0.25, 0.0, size * 0.35)
    ctx.close_path()


def _draw_star_path(ctx: cairo.Context, outer_r: float, inner_r: float, points: int = 5) -> None:
    ctx.new_path()
    for i in range(points * 2):
        angle = -math.pi / 2.0 + i * math.pi / points
        r = outer_r if i % 2 == 0 else inner_r
        px, py = math.cos(angle) * r, math.sin(angle) * r
        if i == 0:
            ctx.move_to(px, py)
        else:
            ctx.line_to(px, py)
    ctx.close_path()


def _draw_label_pill(ctx: cairo.Context, text: str, x: float, y: float, font_size: float = 28.0) -> None:
    if not text:
        return
    ctx.save()
    ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(font_size)
    ext = text_extents(ctx, text)
    pad_x, pad_y = 18.0, 10.0
    bw = ext.width + pad_x * 2
    bh = ext.height + pad_y * 2
    bx = x - bw / 2.0
    by = y - bh / 2.0
    rounded_rect(ctx, bx, by, bw, bh, bh / 2.0)
    ctx.set_source_rgba(*hex_to_rgba("#0B0D12", 0.82))
    ctx.fill_preserve()
    ctx.set_source_rgba(*hex_to_rgba(COR_AMARELO, 0.85))
    ctx.set_line_width(3.0)
    ctx.stroke()

    ctx.set_source_rgb(*hex_to_rgb(COR_BRANCO))
    ctx.move_to(x - ext.width / 2.0 - ext.x_bearing, y + ext.height / 2.0 - (ext.height + ext.y_bearing))
    ctx.show_text(text)
    ctx.restore()


# ---------------------------------------------------------------------------
# Registro de Objetos Ilustrados
# ---------------------------------------------------------------------------


def _obj_varinha(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.rotate(-0.42 + math.sin(t * 3.0) * 0.06)
    # Cabo de madeira
    ctx.set_source_rgb(*hex_to_rgb("#6E472B"))
    rounded_rect(ctx, -95.0, -9.0, 170.0, 18.0, 8.0)
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb("#3D2414"))
    ctx.set_line_width(3.5)
    ctx.stroke()
    # Ponta brilhante
    ponta_cor = cor or COR_CIANO
    g = cairo.RadialGradient(82.0, 0.0, 4.0, 82.0, 0.0, 56.0)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(ponta_cor, 0.85))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(ponta_cor, 0.0))
    ctx.set_source(g)
    ctx.arc(82.0, 0.0, 56.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(COR_BRANCO))
    _draw_star_path(ctx, 20.0 + math.sin(t * 7.0) * 3.0, 8.0, points=4)
    ctx.translate(82.0, 0.0)
    _draw_star_path(ctx, 22.0 + math.sin(t * 7.0) * 3.5, 8.0, points=4)
    ctx.fill()
    ctx.restore()


def _obj_escudo_coracao(ctx: cairo.Context, t: float, cor: str | None) -> None:
    pulse = 1.0 + 0.05 * math.sin(t * 4.5)
    shield_col = cor or COR_ROSA
    ctx.save()
    ctx.scale(pulse, pulse)
    # Halo mágico ao redor do escudo
    g = cairo.RadialGradient(0, 0, 20, 0, 0, 128)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(shield_col, 0.42))
    g.add_color_stop_rgba(0.7, *hex_to_rgba(COR_AMARELO, 0.18))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(shield_col, 0.0))
    ctx.set_source(g)
    ctx.arc(0, 0, 128, 0, math.tau)
    ctx.fill()

    # Forma de escudo heráldico suave
    ctx.new_path()
    ctx.move_to(0.0, -92.0)
    ctx.curve_to(52.0, -88.0, 82.0, -68.0, 84.0, -32.0)
    ctx.curve_to(84.0, 34.0, 44.0, 78.0, 0.0, 102.0)
    ctx.curve_to(-44.0, 78.0, -84.0, 34.0, -84.0, -32.0)
    ctx.curve_to(-82.0, -68.0, -52.0, -88.0, 0.0, -92.0)
    ctx.close_path()
    sg = cairo.LinearGradient(0, -92, 0, 102)
    sg.add_color_stop_rgba(0.0, *hex_to_rgba("#FFE5EC", 0.92))
    sg.add_color_stop_rgba(1.0, *hex_to_rgba(shield_col, 0.85))
    ctx.set_source(sg)
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb(COR_AMARELO))
    ctx.set_line_width(7.0)
    ctx.stroke()

    # Coração central
    ctx.save()
    ctx.translate(0.0, -32.0)
    _draw_heart_path(ctx, 48.0)
    ctx.set_source_rgb(*hex_to_rgb("#E84A7F"))
    ctx.fill()
    ctx.restore()
    ctx.restore()


def _obj_raio_energia(ctx: cairo.Context, t: float, cor: str | None) -> None:
    col = cor or "#4AF29B"
    ctx.save()
    # Halo luminoso
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    pts = [(-125.0, -24.0), (-55.0, 8.0), (-15.0, -20.0), (50.0, 14.0), (125.0, -6.0)]
    jitter = math.sin(t * 28.0) * 6.0
    ctx.new_path()
    for idx, (px, py) in enumerate(pts):
        jy = jitter * (1 if idx % 2 == 0 else -1)
        if idx == 0:
            ctx.move_to(px, py + jy)
        else:
            ctx.line_to(px, py + jy)
    ctx.set_source_rgba(*hex_to_rgba(col, 0.35))
    ctx.set_line_width(28.0)
    ctx.stroke_preserve()
    ctx.set_source_rgb(*hex_to_rgb(col))
    ctx.set_line_width(12.0)
    ctx.stroke_preserve()
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.set_line_width(4.5)
    ctx.stroke()
    ctx.restore()


def _obj_livro_magico(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    # Páginas abertas flutuando
    ctx.translate(0.0, math.sin(t * 3.0) * 6.0)
    # Capa
    ctx.set_source_rgb(*hex_to_rgb(cor or "#6A3FA0"))
    rounded_rect(ctx, -102.0, -56.0, 204.0, 118.0, 14.0)
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb(COR_AMARELO))
    ctx.set_line_width(5.0)
    ctx.stroke()
    # Páginas creme
    ctx.set_source_rgb(*hex_to_rgb("#FFF6DF"))
    rounded_rect(ctx, -90.0, -46.0, 86.0, 96.0, 8.0)
    ctx.fill()
    rounded_rect(ctx, 4.0, -46.0, 86.0, 96.0, 8.0)
    ctx.fill()
    # Linhas de texto estilizadas
    ctx.set_source_rgba(*hex_to_rgba("#7A6855", 0.55))
    ctx.set_line_width(4.0)
    for ly in (-26, -8, 10, 28):
        ctx.move_to(-76.0, ly)
        ctx.line_to(-18.0, ly)
        ctx.move_to(18.0, ly)
        ctx.line_to(76.0, ly)
    ctx.stroke()
    # Brilho dourado subindo do livro
    g = cairo.RadialGradient(0.0, -52.0, 6.0, 0.0, -52.0, 74.0)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(COR_AMARELO, 0.65))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(COR_AMARELO, 0.0))
    ctx.set_source(g)
    ctx.arc(0.0, -52.0, 74.0, 0.0, math.tau)
    ctx.fill()
    ctx.restore()


def _obj_pergaminho(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb(cor or "#F4E4BC"))
    rounded_rect(ctx, -84.0, -64.0, 168.0, 128.0, 12.0)
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb("#B58E4C"))
    ctx.set_line_width(5.0)
    ctx.stroke()
    # Rolos superior e inferior
    ctx.set_source_rgb(*hex_to_rgb("#D8B878"))
    rounded_rect(ctx, -96.0, -76.0, 192.0, 24.0, 12.0)
    ctx.fill()
    rounded_rect(ctx, -96.0, 52.0, 192.0, 24.0, 12.0)
    ctx.fill()
    ctx.restore()


def _obj_coracao_brilhante(ctx: cairo.Context, t: float, cor: str | None) -> None:
    col = cor or COR_ROSA
    beat = 1.0 + 0.08 * abs(math.sin(t * 4.0))
    ctx.save()
    ctx.scale(beat, beat)
    g = cairo.RadialGradient(0, 10, 10, 0, 10, 110)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(col, 0.55))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(col, 0.0))
    ctx.set_source(g)
    ctx.arc(0, 10, 110, 0, math.tau)
    ctx.fill()
    ctx.translate(0.0, -58.0)
    _draw_heart_path(ctx, 74.0)
    ctx.set_source_rgb(*hex_to_rgb(col))
    ctx.fill_preserve()
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.set_line_width(5.0)
    ctx.stroke()
    ctx.restore()


def _obj_estrela_brilho(ctx: cairo.Context, t: float, cor: str | None) -> None:
    col = cor or COR_AMARELO
    ctx.save()
    ctx.rotate(t * 0.9)
    g = cairo.RadialGradient(0, 0, 10, 0, 0, 95)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(col, 0.6))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(col, 0.0))
    ctx.set_source(g)
    ctx.arc(0, 0, 95, 0, math.tau)
    ctx.fill()
    _draw_star_path(ctx, 64.0, 26.0, points=5)
    ctx.set_source_rgb(*hex_to_rgb(col))
    ctx.fill_preserve()
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.set_line_width(4.0)
    ctx.stroke()
    ctx.restore()


def _obj_marca_raio(ctx: cairo.Context, t: float, cor: str | None) -> None:
    col = cor or COR_AMARELO
    ctx.save()
    # Medalhão brilhante com símbolo geométrico de raio
    g = cairo.RadialGradient(0, 0, 12, 0, 0, 95)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(col, 0.52))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(col, 0.0))
    ctx.set_source(g)
    ctx.arc(0, 0, 95, 0, math.tau)
    ctx.fill()
    ctx.new_path()
    ctx.move_to(14.0, -76.0)
    ctx.line_to(-32.0, 4.0)
    ctx.line_to(4.0, 4.0)
    ctx.line_to(-16.0, 76.0)
    ctx.line_to(36.0, -8.0)
    ctx.line_to(-2.0, -8.0)
    ctx.close_path()
    ctx.set_source_rgb(*hex_to_rgb(col))
    ctx.fill_preserve()
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.set_line_width(4.5)
    ctx.stroke()
    ctx.restore()


def _obj_balao_texto(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    rounded_rect(ctx, -125.0, -56.0, 250.0, 102.0, 28.0)
    ctx.set_source_rgba(*hex_to_rgba(cor or "#1D2645", 0.92))
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb(COR_CIANO))
    ctx.set_line_width(5.5)
    ctx.stroke()
    # Pontinha do balão
    ctx.new_path()
    ctx.move_to(-20.0, 44.0)
    ctx.line_to(0.0, 74.0)
    ctx.line_to(20.0, 44.0)
    ctx.close_path()
    ctx.set_source_rgba(*hex_to_rgba(cor or "#1D2645", 0.92))
    ctx.fill()
    ctx.restore()


def _obj_placa_numero(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    rounded_rect(ctx, -84.0, -62.0, 168.0, 124.0, 22.0)
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_AMARELO))
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb("#C3921A"))
    ctx.set_line_width(6.0)
    ctx.stroke()
    ctx.restore()


def _obj_seta(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    shift = math.sin(t * 6.0) * 8.0
    ctx.translate(shift, 0.0)
    ctx.new_path()
    ctx.move_to(-76.0, -18.0)
    ctx.line_to(18.0, -18.0)
    ctx.line_to(18.0, -44.0)
    ctx.line_to(82.0, 0.0)
    ctx.line_to(18.0, 44.0)
    ctx.line_to(18.0, 18.0)
    ctx.line_to(-76.0, 18.0)
    ctx.close_path()
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_AMARELO))
    ctx.fill_preserve()
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.set_line_width(4.0)
    ctx.stroke()
    ctx.restore()


def _obj_lupa(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgb(*hex_to_rgb("#C3921A"))
    ctx.set_line_width(18.0)
    ctx.move_to(36.0, 36.0)
    ctx.line_to(84.0, 84.0)
    ctx.stroke()
    ctx.set_source_rgba(*hex_to_rgba(cor or COR_CIANO, 0.32))
    ctx.arc(-8.0, -8.0, 56.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(COR_AMARELO))
    ctx.set_line_width(11.0)
    ctx.arc(-8.0, -8.0, 56.0, 0.0, math.tau)
    ctx.stroke()
    ctx.restore()


def _obj_ampulheta(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb(COR_AMARELO))
    rounded_rect(ctx, -58.0, -76.0, 116.0, 18.0, 8.0)
    ctx.fill()
    rounded_rect(ctx, -58.0, 58.0, 116.0, 18.0, 8.0)
    ctx.fill()
    ctx.set_source_rgba(*hex_to_rgba(cor or COR_CIANO, 0.45))
    ctx.move_to(-44.0, -58.0)
    ctx.line_to(44.0, -58.0)
    ctx.line_to(0.0, 0.0)
    ctx.line_to(44.0, 58.0)
    ctx.line_to(-44.0, 58.0)
    ctx.line_to(0.0, 0.0)
    ctx.close_path()
    ctx.fill_preserve()
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.set_line_width(4.0)
    ctx.stroke()
    ctx.restore()


def _obj_escudo_runas(ctx: cairo.Context, t: float, cor: str | None) -> None:
    col = cor or COR_CIANO
    ctx.save()
    ctx.rotate(t * 0.55)
    ctx.set_source_rgba(*hex_to_rgba(col, 0.20))
    ctx.arc(0.0, 0.0, 88.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(col))
    ctx.set_line_width(5.5)
    ctx.arc(0.0, 0.0, 88.0, 0.0, math.tau)
    ctx.stroke()
    ctx.set_dash([14.0, 10.0])
    ctx.set_source_rgb(*hex_to_rgb(COR_AMARELO))
    ctx.set_line_width(4.0)
    ctx.arc(0.0, 0.0, 64.0, 0.0, math.tau)
    ctx.stroke()
    ctx.set_dash([])
    ctx.restore()


def _obj_calculadora(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb("#30384D"))
    rounded_rect(ctx, -72.0, -88.0, 144.0, 176.0, 18.0)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_CIANO))
    rounded_rect(ctx, -52.0, -68.0, 104.0, 34.0, 7.0)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb("#1A1E2B"))
    for row in range(3):
        for col in range(3):
            cx = -42.0 + col * 42.0
            cy = -12.0 + row * 34.0
            ctx.arc(cx, cy, 10.0 + 1.5 * math.sin(t * 4.0 + row + col), 0.0, math.tau)
            ctx.fill()
    ctx.restore()


def _obj_globo(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.rotate(math.sin(t * 1.8) * 0.08)
    ctx.set_source_rgb(*hex_to_rgb(cor or "#55C6A9"))
    ctx.arc(0.0, 0.0, 82.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb("#F5C542"))
    ctx.set_line_width(8.0)
    ctx.arc(0.0, 0.0, 82.0, -math.pi * 0.75, math.pi * 0.75)
    ctx.stroke()
    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.55)
    ctx.set_line_width(5.0)
    ctx.move_to(-82.0, 0.0)
    ctx.curve_to(-28.0, -42.0, 28.0, 42.0, 82.0, 0.0)
    ctx.stroke()
    ctx.restore()


def _obj_grafico(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgba(*hex_to_rgba("#0B0D12", 0.72))
    rounded_rect(ctx, -110.0, -82.0, 220.0, 164.0, 16.0)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(COR_BRANCO))
    ctx.set_line_width(5.0)
    ctx.move_to(-82.0, 50.0)
    ctx.line_to(-82.0, -52.0)
    ctx.move_to(-82.0, 50.0)
    ctx.line_to(82.0, 50.0)
    ctx.stroke()
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_CIANO))
    ctx.set_line_width(9.0)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.move_to(-68.0, 30.0)
    ctx.curve_to(-35.0, 18.0, -18.0, -34.0, 12.0, -4.0)
    ctx.curve_to(38.0, 18.0, 54.0, -38.0, 68.0, -48.0)
    ctx.stroke()
    ctx.restore()


def _contorno(ctx: cairo.Context, largura: float = 4.0) -> None:
    """Preenche o caminho atual preservando-o e o contorna em tom escuro."""
    ctx.fill_preserve()
    ctx.save()
    ctx.set_source_rgba(0.04, 0.05, 0.09, 0.85)
    ctx.set_line_width(largura)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.stroke()
    ctx.restore()


def _obj_lampada(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    brilho = 0.55 + 0.25 * math.sin(t * 4.0)
    g = cairo.RadialGradient(0.0, -20.0, 10.0, 0.0, -20.0, 120.0)
    g.add_color_stop_rgba(0.0, *hex_to_rgba(cor or COR_AMARELO, brilho))
    g.add_color_stop_rgba(1.0, *hex_to_rgba(cor or COR_AMARELO, 0.0))
    ctx.set_source(g)
    ctx.arc(0.0, -20.0, 120.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_AMARELO))
    ctx.arc(0.0, -22.0, 52.0, 0.0, math.tau)
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb("#9AA3B8"))
    rounded_rect(ctx, -26.0, 24.0, 52.0, 38.0, 8.0)
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb("#FFFFFF"))
    ctx.set_line_width(5.0)
    ctx.move_to(-14.0, -4.0)
    ctx.line_to(-6.0, -30.0)
    ctx.line_to(6.0, -4.0)
    ctx.line_to(14.0, -30.0)
    ctx.stroke()
    ctx.restore()


def _obj_foguete(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.rotate(0.35)
    ctx.translate(0.0, math.sin(t * 6.0) * 4.0)
    chama = 26.0 + 10.0 * math.sin(t * 18.0)
    ctx.set_source_rgb(*hex_to_rgb("#FF9F1C"))
    ctx.move_to(-16.0, 62.0)
    ctx.line_to(0.0, 62.0 + chama * 2.0)
    ctx.line_to(16.0, 62.0)
    ctx.close_path()
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb("#E63946"))
    ctx.move_to(-30.0, 20.0)
    ctx.line_to(-62.0, 70.0)
    ctx.line_to(-24.0, 56.0)
    ctx.close_path()
    ctx.move_to(30.0, 20.0)
    ctx.line_to(62.0, 70.0)
    ctx.line_to(24.0, 56.0)
    ctx.close_path()
    _contorno(ctx, 3.5)
    ctx.set_source_rgb(*hex_to_rgb(cor or "#F1F5F9"))
    ctx.move_to(0.0, -100.0)
    ctx.curve_to(46.0, -50.0, 36.0, 30.0, 28.0, 66.0)
    ctx.line_to(-28.0, 66.0)
    ctx.curve_to(-36.0, 30.0, -46.0, -50.0, 0.0, -100.0)
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb(COR_CIANO))
    ctx.arc(0.0, -20.0, 16.0, 0.0, math.tau)
    _contorno(ctx, 3.5)
    ctx.restore()


def _engrenagem_path(ctx: cairo.Context, r_ext: float, r_int: float, dentes: int) -> None:
    ctx.new_path()
    passo = math.tau / dentes
    for i in range(dentes):
        a = i * passo
        for ang, raio in ((a, r_int), (a + passo * 0.15, r_ext), (a + passo * 0.5, r_ext), (a + passo * 0.65, r_int)):
            px, py = math.cos(ang) * raio, math.sin(ang) * raio
            if i == 0 and ang == a:
                ctx.move_to(px, py)
            else:
                ctx.line_to(px, py)
    ctx.close_path()


def _obj_engrenagem(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.rotate(t * 0.9)
    ctx.set_source_rgb(*hex_to_rgb(cor or "#9AA3B8"))
    _engrenagem_path(ctx, 78.0, 62.0, 10)
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb("#1B2236"))
    ctx.arc(0.0, 0.0, 26.0, 0.0, math.tau)
    ctx.fill()
    ctx.restore()


def _obj_atomo(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    c = cor or COR_CIANO
    ctx.set_line_width(5.0)
    for k in range(3):
        ctx.save()
        ctx.rotate(k * math.pi / 3.0)
        ctx.scale(1.0, 0.36)
        ctx.set_source_rgba(*hex_to_rgba(c, 0.9))
        ctx.arc(0.0, 0.0, 88.0, 0.0, math.tau)
        ctx.stroke()
        ctx.restore()
        ang = t * 2.4 + k * 2.1
        ctx.save()
        ctx.rotate(k * math.pi / 3.0)
        ctx.set_source_rgb(*hex_to_rgb(COR_AMARELO))
        ctx.arc(math.cos(ang) * 88.0, math.sin(ang) * 88.0 * 0.36, 9.0, 0.0, math.tau)
        ctx.fill()
        ctx.restore()
    ctx.set_source_rgb(*hex_to_rgb(COR_ROSA))
    ctx.arc(0.0, 0.0, 17.0, 0.0, math.tau)
    _contorno(ctx, 3.5)
    ctx.restore()


def _obj_relogio(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_AMARELO))
    ctx.arc(0.0, 0.0, 78.0, 0.0, math.tau)
    _contorno(ctx, 6.0)
    ctx.set_source_rgb(*hex_to_rgb("#FFFDF5"))
    ctx.arc(0.0, 0.0, 64.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb("#1B2236"))
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for h in range(12):
        a = h * math.pi / 6.0
        ctx.set_line_width(4.0 if h % 3 else 7.0)
        ctx.move_to(math.cos(a) * 52.0, math.sin(a) * 52.0)
        ctx.line_to(math.cos(a) * 60.0, math.sin(a) * 60.0)
        ctx.stroke()
    for ang, comp, larg in ((t * 0.3, 34.0, 7.0), (t * 3.6, 50.0, 4.0)):
        ctx.set_line_width(larg)
        ctx.move_to(0.0, 0.0)
        ctx.line_to(math.cos(ang - math.pi / 2) * comp, math.sin(ang - math.pi / 2) * comp)
        ctx.stroke()
    ctx.restore()


def _obj_cadeado(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    abre = 0.5 + 0.5 * math.sin(t * 1.6)
    ctx.set_source_rgb(*hex_to_rgb("#C8CFDD"))
    ctx.set_line_width(14.0)
    ctx.arc(0.0, -22.0 - 8.0 * abre, 34.0, math.pi, math.tau)
    ctx.line_to(34.0, -6.0)
    ctx.move_to(-34.0, -22.0 - 8.0 * abre)
    ctx.line_to(-34.0, -6.0)
    ctx.stroke()
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_AMARELO))
    rounded_rect(ctx, -56.0, -8.0, 112.0, 88.0, 16.0)
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb("#1B2236"))
    ctx.arc(0.0, 28.0, 11.0, 0.0, math.tau)
    ctx.fill()
    ctx.rectangle(-5.0, 30.0, 10.0, 26.0)
    ctx.fill()
    ctx.restore()


def _obj_chave(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.rotate(-0.5 + math.sin(t * 2.0) * 0.05)
    ctx.set_source_rgb(*hex_to_rgb(cor or COR_AMARELO))
    ctx.arc(-58.0, 0.0, 34.0, 0.0, math.tau)
    _contorno(ctx)
    rounded_rect(ctx, -26.0, -9.0, 124.0, 18.0, 6.0)
    _contorno(ctx, 3.5)
    ctx.rectangle(62.0, 8.0, 14.0, 28.0)
    ctx.rectangle(84.0, 8.0, 12.0, 20.0)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb("#1B2236"))
    ctx.arc(-58.0, 0.0, 14.0, 0.0, math.tau)
    ctx.fill()
    ctx.restore()


def _obj_planeta(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.rotate(-0.35)
    ctx.set_source_rgba(*hex_to_rgba("#F5C542", 0.9))
    ctx.set_line_width(10.0)
    ctx.save()
    ctx.scale(1.0, 0.28)
    ctx.arc(0.0, 0.0, 112.0, math.pi, math.tau)
    ctx.restore()
    ctx.stroke()
    ctx.set_source_rgb(*hex_to_rgb(cor or "#7B6CF6"))
    ctx.arc(0.0, 0.0, 68.0, 0.0, math.tau)
    _contorno(ctx)
    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.18)
    for oy in (-26.0, 2.0, 28.0):
        ctx.set_line_width(9.0)
        ctx.move_to(-math.sqrt(max(0.0, 68.0**2 - oy**2)) + 6.0, oy)
        ctx.line_to(math.sqrt(max(0.0, 68.0**2 - oy**2)) - 6.0, oy)
        ctx.stroke()
    ctx.set_source_rgba(*hex_to_rgba("#F5C542", 0.9))
    ctx.set_line_width(10.0)
    ctx.save()
    ctx.scale(1.0, 0.28)
    ctx.arc(0.0, 0.0, 112.0, 0.0, math.pi)
    ctx.restore()
    ctx.stroke()
    ctx.restore()


def _obj_nuvem(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.translate(math.sin(t * 1.2) * 8.0, 0.0)
    ctx.set_source_rgb(*hex_to_rgb(cor or "#EAF2FF"))
    for cx, cy, r in ((-46.0, 14.0, 34.0), (-8.0, -14.0, 44.0), (38.0, 6.0, 36.0), (0.0, 22.0, 36.0)):
        ctx.arc(cx, cy, r, 0.0, math.tau)
        ctx.fill()
    ctx.restore()


def _obj_arvore(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb("#7A4B2A"))
    rounded_rect(ctx, -14.0, 20.0, 28.0, 70.0, 6.0)
    _contorno(ctx, 3.5)
    ctx.rotate(math.sin(t * 1.5) * 0.015)
    ctx.set_source_rgb(*hex_to_rgb(cor or "#3FB06B"))
    for cx, cy, r in ((0.0, -34.0, 46.0), (-34.0, 4.0, 38.0), (34.0, 4.0, 38.0)):
        ctx.arc(cx, cy, r, 0.0, math.tau)
        _contorno(ctx, 3.5)
    ctx.restore()


def _obj_casa(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb("#F3E3C3"))
    ctx.rectangle(-60.0, -10.0, 120.0, 82.0)
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb(cor or "#E4572E"))
    ctx.move_to(-78.0, -8.0)
    ctx.line_to(0.0, -74.0)
    ctx.line_to(78.0, -8.0)
    ctx.close_path()
    _contorno(ctx)
    ctx.set_source_rgb(*hex_to_rgb("#6E472B"))
    ctx.rectangle(-14.0, 30.0, 28.0, 42.0)
    ctx.fill()
    ctx.set_source_rgba(*hex_to_rgba(COR_AMARELO, 0.75 + 0.25 * math.sin(t * 3.0)))
    ctx.rectangle(-48.0, 8.0, 24.0, 22.0)
    ctx.rectangle(24.0, 8.0, 24.0, 22.0)
    ctx.fill()
    ctx.restore()


def _obj_bussola(ctx: cairo.Context, t: float, cor: str | None) -> None:
    ctx.save()
    ctx.set_source_rgb(*hex_to_rgb(cor or "#C9A227"))
    ctx.arc(0.0, 0.0, 78.0, 0.0, math.tau)
    _contorno(ctx, 6.0)
    ctx.set_source_rgb(*hex_to_rgb("#FFFDF5"))
    ctx.arc(0.0, 0.0, 64.0, 0.0, math.tau)
    ctx.fill()
    ctx.rotate(math.sin(t * 1.8) * 0.5 + 0.6)
    ctx.set_source_rgb(*hex_to_rgb("#E63946"))
    ctx.move_to(0.0, -56.0)
    ctx.line_to(12.0, 0.0)
    ctx.line_to(-12.0, 0.0)
    ctx.close_path()
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb("#1B2236"))
    ctx.move_to(0.0, 56.0)
    ctx.line_to(12.0, 0.0)
    ctx.line_to(-12.0, 0.0)
    ctx.close_path()
    ctx.fill()
    ctx.restore()


OBJETOS_REGISTRY: dict[ObjetoTipo, Callable[[cairo.Context, float, str | None], None]] = {
    "lampada": _obj_lampada,
    "foguete": _obj_foguete,
    "engrenagem": _obj_engrenagem,
    "atomo": _obj_atomo,
    "relogio": _obj_relogio,
    "cadeado": _obj_cadeado,
    "chave": _obj_chave,
    "planeta": _obj_planeta,
    "nuvem": _obj_nuvem,
    "arvore": _obj_arvore,
    "casa": _obj_casa,
    "bussola": _obj_bussola,
    "varinha": _obj_varinha,
    "escudo_coracao": _obj_escudo_coracao,
    "raio_energia": _obj_raio_energia,
    "livro_magico": _obj_livro_magico,
    "pergaminho": _obj_pergaminho,
    "coracao_brilhante": _obj_coracao_brilhante,
    "estrela_brilho": _obj_estrela_brilho,
    "marca_raio": _obj_marca_raio,
    "balao_texto": _obj_balao_texto,
    "placa_numero": _obj_placa_numero,
    "seta": _obj_seta,
    "lupa": _obj_lupa,
    "ampulheta": _obj_ampulheta,
    "escudo_runas": _obj_escudo_runas,
    "calculadora": _obj_calculadora,
    "globo": _obj_globo,
    "grafico": _obj_grafico,
}


def desenhar_objeto(
    ctx: cairo.Context,
    obj: ObjetoCena,
    t: float,
    palco_x: float = 0.0,
    palco_y: float = float(ZONA_PALCO[0]),
    palco_w: float = 1080.0,
    palco_h: float = float(ZONA_PALCO[1] - ZONA_PALCO[0]),
) -> None:
    """Desenha um objeto ilustrado no palco com animação de entrada e ritmo contínuo."""
    if t < obj.inicio:
        return
    if obj.duracao is not None and t > obj.inicio + obj.duracao:
        return

    dt = t - obj.inicio
    px = palco_x + obj.x * palco_w
    py = palco_y + obj.y * palco_h
    # Nunca deixa o objeto invadir o título (acima) nem a legenda (abaixo) do palco
    meio_lado = 95.0 * obj.escala
    if palco_h > 2.0 * meio_lado:
        py = clamp(py, palco_y + meio_lado, palco_y + palco_h - meio_lado)

    enter = pop_scale(dt, duration=0.38)
    dx, dy, rot = 0.0, 0.0, 0.0
    extra_scale = 1.0

    if obj.animacao == "flutuar":
        dy = math.sin(dt * 3.0) * 14.0
    elif obj.animacao == "pulso":
        extra_scale = 1.0 + 0.08 * math.sin(dt * 5.2)
    elif obj.animacao == "deslizar_esquerda":
        u = ease_out_cubic(min(1.0, dt / 0.45))
        dx = lerp(-260.0, 0.0, u)
        enter = 1.0
    elif obj.animacao == "deslizar_direita":
        u = ease_out_cubic(min(1.0, dt / 0.45))
        dx = lerp(260.0, 0.0, u)
        enter = 1.0
    elif obj.animacao == "raio_impacto":
        # Avança rápido e vibra no impacto
        u = clamp(dt / 0.35)
        dx = lerp(-220.0, 0.0, ease_out_cubic(u))
        if dt > 0.35:
            dx += math.sin(dt * 45.0) * 5.0
        enter = clamp(dt / 0.12)
    elif obj.animacao == "girar":
        rot = dt * 1.1

    draw_fn = OBJETOS_REGISTRY[obj.tipo]
    scale_total = obj.escala * enter * extra_scale
    if scale_total < 0.01:
        return
    # Halo luminoso + sombra no chão
    _rr = 120.0 * scale_total
    _halo = cairo.RadialGradient(px + dx, py + dy, 0.0, px + dx, py + dy, _rr)
    _halo.add_color_stop_rgba(0.0, 1.0, 0.92, 0.6, 0.22)
    _halo.add_color_stop_rgba(1.0, 1.0, 0.92, 0.6, 0.0)
    ctx.save()
    ctx.set_source(_halo)
    ctx.arc(px + dx, py + dy, _rr, 0.0, math.tau)
    ctx.fill()
    ctx.translate(px + dx, py + dy + 105.0 * scale_total)
    ctx.scale(70.0 * scale_total, 12.0 * scale_total)
    ctx.set_source_rgba(0.0, 0.0, 0.0, 0.28)
    ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
    ctx.fill()
    ctx.restore()

    ctx.save()
    ctx.translate(px + dx, py + dy)
    ctx.scale(scale_total, scale_total)
    ctx.rotate(rot)
    usou_svg = False
    if obj.svg:
        from pipoca.render.svg_draw import desenhar_svg

        usou_svg = desenhar_svg(ctx, obj.svg, tamanho=190.0)
    if not usou_svg:
        draw_fn(ctx, t, obj.cor)
    ctx.restore()

    if obj.label and enter > 0.55:
        label_y = py + dy + (0.0 if (not usou_svg and obj.tipo in ("balao_texto", "placa_numero")) else 110.0 * obj.escala)
        _draw_label_pill(ctx, obj.label, px + dx, label_y, font_size=28.0)


# ---------------------------------------------------------------------------
# Figurantes Genéricos (sempre simbólicos, sem violar copyright)
# ---------------------------------------------------------------------------

FIGURANTES_SUPORTADOS: tuple[FigurantePapel, ...] = (
    "mae_protetora",
    "bebe_berco",
    "figura_sombria",
    "estudioso",
    "cidadao",
    "cientista_lab",
    "explorador",
)


def desenhar_figurante(
    ctx: cairo.Context,
    fig: Figurante,
    t: float,
    palco_x: float = 0.0,
    palco_y: float = float(ZONA_PALCO[0]),
    palco_w: float = 1080.0,
    palco_h: float = float(ZONA_PALCO[1] - ZONA_PALCO[0]),
) -> None:
    """Desenha um figurante genérico estilizado com plaquinha de nome em texto."""
    if t < fig.inicio:
        return
    if fig.duracao is not None and t > fig.inicio + fig.duracao:
        return

    dt = t - fig.inicio
    enter = pop_scale(dt, duration=0.40)
    scale_total = fig.escala * enter
    if scale_total < 0.01:
        return
    px = palco_x + fig.x * palco_w
    py = palco_y + fig.y * palco_h

    bob = math.sin(t * 2.8 + fig.x * 5.0) * 5.0
    dx = 0.0
    if fig.acao == "recuar":
        dx = -35.0 * ease_out_cubic(min(1.0, dt / 0.8))
    elif fig.acao == "lancar":
        dx = 16.0 * math.sin(min(1.0, dt / 0.5) * math.pi)

    ctx.save()
    ctx.translate(px + dx, py + bob)
    ctx.scale(scale_total, scale_total)

    # Sombra no piso do palco
    ctx.save()
    ctx.translate(0.0, 108.0)
    ctx.scale(62.0, 12.0)
    ctx.set_source_rgba(0.0, 0.0, 0.0, 0.35)
    ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
    ctx.fill()
    ctx.restore()

    if fig.papel == "bebe_berco":
        # Berço estilizado fofo + bebê simbólico
        ctx.set_source_rgb(*hex_to_rgb("#8C6239"))
        rounded_rect(ctx, -64.0, 18.0, 128.0, 74.0, 16.0)
        ctx.fill_preserve()
        ctx.set_source_rgb(*hex_to_rgb("#5A3B1E"))
        ctx.set_line_width(4.5)
        ctx.stroke()
        # Grades do berço
        ctx.set_line_width(5.0)
        for gx in (-38, -14, 14, 38):
            ctx.move_to(gx, 24.0)
            ctx.line_to(gx, 86.0)
        ctx.stroke()
        # Cabecinha do bebê simbólico
        ctx.set_source_rgb(*hex_to_rgb("#FFE0BD"))
        ctx.arc(0.0, -4.0, 32.0, 0.0, math.tau)
        ctx.fill()
        # Cobertorzinho azul claro
        ctx.set_source_rgb(*hex_to_rgb(fig.cor))
        rounded_rect(ctx, -46.0, 22.0, 92.0, 44.0, 14.0)
        ctx.fill()
        # Olhinhos fofos
        ctx.set_source_rgb(*hex_to_rgb("#1E2438"))
        ctx.arc(-10.0, -4.0, 4.0, 0.0, math.tau)
        ctx.arc(10.0, -4.0, 4.0, 0.0, math.tau)
        ctx.fill()

    elif fig.papel == "figura_sombria":
        # Silhueta encapuzada genérica (nunca cópia de personagem específico)
        ctx.new_path()
        ctx.move_to(0.0, -104.0)
        ctx.curve_to(56.0, -96.0, 72.0, -20.0, 76.0, 102.0)
        ctx.line_to(-76.0, 102.0)
        ctx.curve_to(-72.0, -20.0, -56.0, -96.0, 0.0, -104.0)
        ctx.close_path()
        ctx.set_source_rgb(*hex_to_rgb("#24293D"))
        ctx.fill_preserve()
        ctx.set_source_rgb(*hex_to_rgb("#4AF29B"))
        ctx.set_line_width(3.5)
        ctx.stroke()
        # Interior do capuz
        ctx.set_source_rgb(*hex_to_rgb("#0B0D12"))
        ctx.arc(0.0, -54.0, 30.0, 0.0, math.tau)
        ctx.fill()
        # Dois pontinhos luminosos simbólicos
        ctx.set_source_rgb(*hex_to_rgb("#4AF29B"))
        ctx.arc(-10.0, -56.0, 4.5, 0.0, math.tau)
        ctx.arc(10.0, -56.0, 4.5, 0.0, math.tau)
        ctx.fill()

    else:
        # Figurante amigável genérico (mae_protetora, estudioso, cidadao)
        # Tronco / capa
        ctx.new_path()
        ctx.move_to(-52.0, 102.0)
        ctx.curve_to(-52.0, 10.0, -42.0, -16.0, 0.0, -16.0)
        ctx.curve_to(42.0, -16.0, 52.0, 10.0, 52.0, 102.0)
        ctx.close_path()
        ctx.set_source_rgb(*hex_to_rgb(fig.cor))
        ctx.fill_preserve()
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.35)
        ctx.set_line_width(4.0)
        ctx.stroke()

        # Aura cálida se for mãe protetora
        if fig.papel == "mae_protetora":
            g = cairo.RadialGradient(0.0, 10.0, 20.0, 0.0, 10.0, 115.0)
            g.add_color_stop_rgba(0.0, *hex_to_rgba(COR_ROSA, 0.32))
            g.add_color_stop_rgba(1.0, *hex_to_rgba(COR_ROSA, 0.0))
            ctx.set_source(g)
            ctx.arc(0.0, 10.0, 115.0, 0.0, math.tau)
            ctx.fill()

        # Cabeça
        ctx.set_source_rgb(*hex_to_rgb("#FFE0BD"))
        ctx.arc(0.0, -54.0, 34.0, 0.0, math.tau)
        ctx.fill()
        # Olhos + sorriso minimalista
        ctx.set_source_rgb(*hex_to_rgb("#1E2438"))
        ctx.arc(-11.0, -56.0, 4.0, 0.0, math.tau)
        ctx.arc(11.0, -56.0, 4.0, 0.0, math.tau)
        ctx.fill()
        ctx.set_line_width(3.5)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.arc(0.0, -48.0, 10.0, math.pi * 0.2, math.pi * 0.8)
        ctx.stroke()

        if fig.papel == "cientista_lab":
            ctx.set_source_rgba(*hex_to_rgba("#3FD0E8", 0.62))
            ctx.set_line_width(5.0)
            ctx.arc(-12.0, -56.0, 14.0, 0.0, math.tau)
            ctx.arc(12.0, -56.0, 14.0, 0.0, math.tau)
            ctx.stroke()
        elif fig.papel == "explorador":
            ctx.set_source_rgb(*hex_to_rgb("#5A6B45"))
            ctx.set_line_width(10.0)
            ctx.move_to(-38.0, -84.0)
            ctx.line_to(38.0, -84.0)
            ctx.stroke()

    ctx.restore()

    # Plaquinha com o nome em texto abaixo do figurante
    if enter > 0.55:
        _draw_label_pill(ctx, fig.nome, px + dx, py + 132.0 * fig.escala, font_size=25.0)


# ---------------------------------------------------------------------------
# Tipografia: Topo (y 150-450) e Legenda (y 1000-1150)
# ---------------------------------------------------------------------------


def _wrap_text(ctx: cairo.Context, text: str, max_width: float) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        candidate = f"{cur} {w}".strip()
        if text_extents(ctx, candidate).width <= max_width or not cur:
            cur = candidate
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _draw_outlined_centered_text(
    ctx: cairo.Context,
    text: str,
    cx: float,
    baseline_y: float,
    fill_rgb: tuple[float, float, float],
    stroke_width: float = 10.0,
) -> None:
    ext = text_extents(ctx, text)
    x = cx - ext.width / 2.0 - ext.x_bearing
    ctx.save()
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    # Sombra suave
    ctx.move_to(x, baseline_y + 5.0)
    ctx.text_path(text)
    ctx.set_source_rgba(0.0, 0.0, 0.0, 0.55)
    ctx.set_line_width(stroke_width + 4.0)
    ctx.stroke()
    # Contorno preto nítido + preenchimento
    ctx.move_to(x, baseline_y)
    ctx.text_path(text)
    ctx.set_source_rgb(*hex_to_rgb(COR_PRETO))
    ctx.set_line_width(stroke_width)
    ctx.stroke_preserve()
    ctx.set_source_rgb(*fill_rgb)
    ctx.fill()
    ctx.restore()


def desenhar_topo(
    ctx: cairo.Context,
    titulo: str,
    subtitulo: str,
    t: float,
    incerto: bool = False,
) -> None:
    """Desenha o título/conceito principal na faixa Topo (y 150-450) com entrada animada."""
    enter = pop_scale(t, duration=0.38)
    if enter < 0.01:
        return
    slide_y = lerp(-36.0, 0.0, ease_out_cubic(min(1.0, t / 0.35)))

    ctx.save()
    ctx.translate(540.0, 245.0 + slide_y)
    ctx.scale(enter, enter)

    ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(58.0)
    lines = _wrap_text(ctx, titulo.upper(), max_width=880.0)[:2]
    line_h = 68.0
    start_y = -((len(lines) - 1) * line_h) / 2.0

    for idx, line in enumerate(lines):
        _draw_outlined_centered_text(
            ctx,
            line,
            cx=0.0,
            baseline_y=start_y + idx * line_h,
            fill_rgb=hex_to_rgb(COR_AMARELO if idx == 0 else COR_BRANCO),
            stroke_width=11.0,
        )

    if subtitulo:
        ctx.set_font_size(32.0)
        sub_y = start_y + len(lines) * line_h + 14.0
        _draw_label_pill(ctx, subtitulo, 0.0, sub_y, font_size=30.0)

    if incerto:
        _draw_label_pill(ctx, "⚠ FATO EM REVISÃO", 0.0, -96.0, font_size=24.0)

    ctx.restore()


def _calcular_palavras_tempo(
    narracao: str,
    duracao: float,
    palavras_tempo: list[PalavraTempo],
) -> list[PalavraTempo]:
    if palavras_tempo:
        return palavras_tempo
    palavras = narracao.split()
    if not palavras:
        return []
    pesos = [max(2, len(p)) for p in palavras]
    total_peso = float(sum(pesos))
    # Pequena margem de 0.15s no início e fim
    ini_global = 0.12
    janela = max(0.5, duracao - 0.24)
    cursor = ini_global
    out: list[PalavraTempo] = []
    for p, peso in zip(palavras, pesos):
        dt = janela * (peso / total_peso)
        out.append(PalavraTempo(palavra=p, inicio=cursor, fim=cursor + dt))
        cursor += dt
    return out


def desenhar_legenda(
    ctx: cairo.Context,
    narracao: str,
    t: float,
    duracao: float,
    palavras_tempo: list[PalavraTempo] | None = None,
) -> None:
    """Desenha legenda na faixa y ~1000-1150 com contorno preto, destaque amarelo e pop na palavra ativa."""
    itens = _calcular_palavras_tempo(narracao, duracao, palavras_tempo or [])
    if not itens:
        return

    # Agrupa em blocos curtos de até 4 palavras para leitura rápida em Shorts
    grupos: list[list[PalavraTempo]] = []
    bloco: list[PalavraTempo] = []
    chars = 0
    for item in itens:
        if bloco and (len(bloco) >= 4 or chars + len(item.palavra) > 22):
            grupos.append(bloco)
            bloco = []
            chars = 0
        bloco.append(item)
        chars += len(item.palavra) + 1
    if bloco:
        grupos.append(bloco)

    # Encontra grupo ativo no instante t
    grupo_ativo = grupos[-1]
    for g in grupos:
        if t <= g[-1].fim + 0.08:
            grupo_ativo = g
            break

    ctx.save()
    ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(52.0)

    # Calcula escala e largura real (considerando pop da palavra ativa) para evitar sobreposição
    space_w = 26.0
    styled: list[tuple[PalavraTempo, float, float, tuple[float, float, float]]] = []
    for item in grupo_ativo:
        ativo = item.inicio <= t <= item.fim + 0.06
        scale = 1.0
        fill_rgb = hex_to_rgb(COR_BRANCO)
        if ativo:
            dt_w = max(0.0, t - item.inicio)
            # Pop suave com overshoot na palavra falada
            pop = ease_out_back(min(1.0, dt_w / 0.16), overshoot=2.2)
            scale = lerp(1.0, 1.18, clamp(pop, 0.0, 1.25))
            fill_rgb = hex_to_rgb(COR_AMARELO)
        raw_w = text_extents(ctx, item.palavra).width
        styled.append((item, raw_w * scale, scale, fill_rgb))

    total_w = sum(w for _, w, _, _ in styled) + space_w * max(0, len(styled) - 1)
    cursor_x = 540.0 - total_w / 2.0
    baseline_y = 1090.0

    for item, scaled_w, scale, fill_rgb in styled:
        word_cx = cursor_x + scaled_w / 2.0
        ctx.save()
        ctx.translate(word_cx, baseline_y - 16.0)
        ctx.scale(scale, scale)
        _draw_outlined_centered_text(
            ctx,
            item.palavra,
            cx=0.0,
            baseline_y=16.0,
            fill_rgb=fill_rgb,
            stroke_width=12.0,
        )
        ctx.restore()
        cursor_x += scaled_w + space_w

    ctx.restore()


def desenhar_zonas_seguras(ctx: cairo.Context, w: int = 1080, h: int = 1920) -> None:
    """Overlay de pré-visualização mostrando zonas seguras do Shorts/Reels e faixas do layout."""
    ctx.save()
    # Margens conservadoras para Shorts/Reels/TikTok
    ctx.set_source_rgba(1.0, 0.25, 0.35, 0.28)
    ctx.rectangle(0, h - 250, w, 250)
    ctx.fill()
    ctx.rectangle(0, 0, w, 120)
    ctx.fill()
    ctx.rectangle(w - 145, 0, 145, h)
    ctx.fill()
    ctx.rectangle(0, 0, 60, h)
    ctx.fill()
    # Faixa direita destacada
    ctx.set_source_rgba(1.0, 0.25, 0.35, 0.22)
    ctx.rectangle(w - 145, 860, 145, h - 250 - 860)
    ctx.fill()

    # Linhas guia das faixas
    ctx.set_dash([12.0, 10.0])
    ctx.set_line_width(2.5)
    ctx.set_source_rgba(0.25, 0.85, 0.95, 0.7)
    for y, nome in (
        (120, "MARGEM SUPERIOR (120px)"),
        (150, "TOPO (150-450)"),
        (450, "PALCO (450-950)"),
        (1000, "LEGENDA (1000-1150)"),
        (1150, "PIPOCA (1150-1900)"),
        (h - 250, "ZONA SEGURA INFERIOR (250px)"),
    ):
        ctx.move_to(0, y)
        ctx.line_to(w, y)
        ctx.stroke()
        ctx.set_dash([])
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(22.0)
        ctx.set_source_rgba(0.25, 0.90, 1.0, 0.92)
        ctx.move_to(24, y + 26)
        ctx.show_text(nome)
        ctx.set_dash([12.0, 10.0])
        ctx.set_source_rgba(0.25, 0.85, 0.95, 0.7)

    ctx.restore()
