"""Cenários ilustrados vetoriais com profundidade, parallax (3+ camadas) e cache de camadas fixas."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from pipoca.render.cairo_compat import cairo, hex_to_rgb, hex_to_rgba, rounded_rect
from pipoca.schema.roteiro import CenarioTipo

WIDTH = 1080
HEIGHT = 1920
GLOW_SCALE = 4  # Brilhos/desfoques renderizados em 1/4 da resolução (270x480)


@dataclass
class _Particula:
    x: float
    y: float
    r: float
    vx: float
    vy: float
    phase: float
    color: tuple[float, float, float]


@dataclass
class _CenarioCache:
    sky: cairo.ImageSurface
    far: cairo.ImageSurface
    mid: cairo.ImageSurface
    glow_low: cairo.ImageSurface
    vignette: cairo.ImageSurface
    particulas: list[_Particula] = field(default_factory=list)


_CACHE: dict[tuple[CenarioTipo, int, int], _CenarioCache] = {}

CENARIOS_SUPORTADOS: tuple[CenarioTipo, ...] = (
    "noite_magica",
    "quarto_encantado",
    "biblioteca_antiga",
    "campo_energia",
    "ceu_estrelado",
    "laboratorio",
    "espaco_sideral",
)


def limpar_cache_cenarios() -> None:
    _CACHE.clear()


def _make_vignette(w: int, h: int) -> cairo.ImageSurface:
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(surf)
    cx, cy = w * 0.5, h * 0.48
    grad = cairo.RadialGradient(cx, cy, w * 0.35, cx, cy, max(w, h) * 0.72)
    grad.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.0)
    grad.add_color_stop_rgba(0.68, 0.02, 0.02, 0.06, 0.16)
    grad.add_color_stop_rgba(1.0, 0.01, 0.01, 0.04, 0.58)
    ctx.set_source(grad)
    ctx.paint()
    return surf


def _build_noite_magica(w: int, h: int) -> _CenarioCache:
    rng = random.Random(42)

    # 1. Céu noturno estrelado
    sky = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(sky)
    g = cairo.LinearGradient(0, 0, 0, h)
    g.add_color_stop_rgb(0.0, *hex_to_rgb("#070B1E"))
    g.add_color_stop_rgb(0.45, *hex_to_rgb("#131B3E"))
    g.add_color_stop_rgb(0.82, *hex_to_rgb("#1E244A"))
    g.add_color_stop_rgb(1.0, *hex_to_rgb("#0F1326"))
    c.set_source(g)
    c.paint()

    # Estrelas fixas
    for _ in range(95):
        sx = rng.uniform(20, w - 20)
        sy = rng.uniform(20, h * 0.62)
        sr = rng.uniform(1.2, 3.2)
        alpha = rng.uniform(0.35, 0.9)
        c.set_source_rgba(0.95, 0.97, 1.0, alpha)
        c.arc(sx, sy, sr, 0, math.tau)
        c.fill()

    # Lua crescente
    mx, my = w * 0.78, h * 0.16
    c.set_source_rgb(*hex_to_rgb("#FFF3C4"))
    c.arc(mx, my, 62, 0, math.tau)
    c.fill()
    c.set_source_rgb(*hex_to_rgb("#0D1330"))
    c.arc(mx - 24, my - 12, 54, 0, math.tau)
    c.fill()

    # 2. Camada distante (montanhas e torres em silhueta) — extra largura para parallax
    far = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 160, h)
    cf = cairo.Context(far)
    cf.translate(80, 0)
    cf.set_source_rgb(*hex_to_rgb("#161D3B"))
    cf.move_to(-100, h)
    cf.line_to(-100, h * 0.66)
    cf.line_to(120, h * 0.56)
    cf.line_to(290, h * 0.63)
    cf.line_to(480, h * 0.53)
    cf.line_to(680, h * 0.62)
    cf.line_to(860, h * 0.54)
    cf.line_to(w + 100, h * 0.65)
    cf.line_to(w + 100, h)
    cf.close_path()
    cf.fill()

    # Silhueta de vila/casinha distante com janelinha quente
    cf.set_source_rgb(*hex_to_rgb("#1E274D"))
    cf.rectangle(690, h * 0.57, 110, 95)
    cf.fill()
    cf.move_to(675, h * 0.57)
    cf.line_to(745, h * 0.51)
    cf.line_to(815, h * 0.57)
    cf.close_path()
    cf.fill()
    cf.set_source_rgb(*hex_to_rgb("#F5C542"))
    rounded_rect(cf, 728, h * 0.59, 32, 34, 6)
    cf.fill()

    # 3. Camada intermediária (colinas + chão da Pipoca + árvores estilizadas)
    mid = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 200, h)
    cm = cairo.Context(mid)
    cm.translate(100, 0)
    cm.set_source_rgb(*hex_to_rgb("#11172E"))
    cm.move_to(-120, h)
    cm.line_to(-120, h * 0.78)
    cm.curve_to(240, h * 0.72, 760, h * 0.73, w + 120, h * 0.79)
    cm.line_to(w + 120, h)
    cm.close_path()
    cm.fill()

    # Chão/plataforma suave onde a Pipoca pisa
    ground_g = cairo.LinearGradient(0, h * 0.84, 0, h)
    ground_g.add_color_stop_rgb(0.0, *hex_to_rgb("#1C2342"))
    ground_g.add_color_stop_rgb(1.0, *hex_to_rgb("#0A0D1C"))
    cm.set_source(ground_g)
    cm.rectangle(-120, h * 0.85, w + 240, h * 0.16)
    cm.fill()

    # Pinheiros laterais
    for tx, ty, ts in ((-30, h * 0.78, 1.1), (95, h * 0.80, 0.85), (970, h * 0.79, 1.05)):
        cm.set_source_rgb(*hex_to_rgb("#0C1124"))
        for layer in range(3):
            ly = ty - layer * 52 * ts
            lw = (66 - layer * 14) * ts
            cm.move_to(tx, ly - 74 * ts)
            cm.line_to(tx - lw, ly)
            cm.line_to(tx + lw, ly)
            cm.close_path()
            cm.fill()

    # 4. Glow atmosférico em 1/4 da resolução
    gw, gh = w // GLOW_SCALE, h // GLOW_SCALE
    glow_low = cairo.ImageSurface(cairo.FORMAT_ARGB32, gw, gh)
    cg = cairo.Context(glow_low)
    # Halo da lua
    mg = cairo.RadialGradient(mx / GLOW_SCALE, my / GLOW_SCALE, 8, mx / GLOW_SCALE, my / GLOW_SCALE, 95)
    mg.add_color_stop_rgba(0.0, *hex_to_rgba("#FFEFA8", 0.36))
    mg.add_color_stop_rgba(1.0, *hex_to_rgba("#FFEFA8", 0.0))
    cg.set_source(mg)
    cg.paint()
    # Luz ciano mágica no palco central
    sg = cairo.RadialGradient(gw * 0.5, gh * 0.38, 10, gw * 0.5, gh * 0.38, 145)
    sg.add_color_stop_rgba(0.0, *hex_to_rgba("#3FD0E8", 0.22))
    sg.add_color_stop_rgba(1.0, *hex_to_rgba("#3FD0E8", 0.0))
    cg.set_source(sg)
    cg.paint()

    particulas = [
        _Particula(
            x=rng.uniform(40, w - 40),
            y=rng.uniform(120, h * 0.85),
            r=rng.uniform(2.5, 6.0),
            vx=rng.uniform(-12, 12),
            vy=rng.uniform(-24, -8),
            phase=rng.uniform(0, math.tau),
            color=hex_to_rgb("#F5C542") if i % 2 == 0 else hex_to_rgb("#3FD0E8"),
        )
        for i in range(28)
    ]

    return _CenarioCache(
        sky=sky,
        far=far,
        mid=mid,
        glow_low=glow_low,
        vignette=_make_vignette(w, h),
        particulas=particulas,
    )


def _build_quarto_encantado(w: int, h: int) -> _CenarioCache:
    rng = random.Random(101)

    # 1. Parede noturna aconchegante
    sky = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(sky)
    g = cairo.LinearGradient(0, 0, 0, h)
    g.add_color_stop_rgb(0.0, *hex_to_rgb("#161329"))
    g.add_color_stop_rgb(0.55, *hex_to_rgb("#241E3E"))
    g.add_color_stop_rgb(1.0, *hex_to_rgb("#120F22"))
    c.set_source(g)
    c.paint()

    # Papel de parede com listras bem sutis
    c.set_source_rgba(1.0, 1.0, 1.0, 0.025)
    for x in range(0, w, 68):
        c.rectangle(x, 0, 26, h)
        c.fill()

    # 2. Camada distante: janela em arco mostrando céu estrelado
    far = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 160, h)
    cf = cairo.Context(far)
    cf.translate(80, 0)
    wx, wy, ww, wh = w * 0.5 - 170, 240, 340, 420
    cf.new_path()
    cf.arc(wx + ww / 2, wy + ww / 2, ww / 2, math.pi, math.tau)
    cf.line_to(wx + ww, wy + wh)
    cf.line_to(wx, wy + wh)
    cf.close_path()
    cf.set_source_rgb(*hex_to_rgb("#0B1433"))
    cf.fill_preserve()
    cf.set_source_rgb(*hex_to_rgb("#42366B"))
    cf.set_line_width(14)
    cf.stroke()

    # Grade da janela
    cf.set_source_rgb(*hex_to_rgb("#3A2F5E"))
    cf.set_line_width(9)
    cf.move_to(wx + ww / 2, wy)
    cf.line_to(wx + ww / 2, wy + wh)
    cf.move_to(wx, wy + wh * 0.55)
    cf.line_to(wx + ww, wy + wh * 0.55)
    cf.stroke()

    # 3. Camada intermediária: cortinas laterais + piso de madeira
    mid = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 200, h)
    cm = cairo.Context(mid)
    cm.translate(100, 0)
    # Cortinas escuras nas bordas
    cm.set_source_rgb(*hex_to_rgb("#2C214A"))
    cm.move_to(-100, 0)
    cm.line_to(115, 0)
    cm.curve_to(85, 420, 45, 760, 15, 1180)
    cm.line_to(-100, 1180)
    cm.close_path()
    cm.fill()

    cm.move_to(w + 100, 0)
    cm.line_to(w - 115, 0)
    cm.curve_to(w - 85, 420, w - 45, 760, w - 15, 1180)
    cm.line_to(w + 100, 1180)
    cm.close_path()
    cm.fill()

    # Piso de madeira quente
    floor_g = cairo.LinearGradient(0, h * 0.82, 0, h)
    floor_g.add_color_stop_rgb(0.0, *hex_to_rgb("#3B2834"))
    floor_g.add_color_stop_rgb(1.0, *hex_to_rgb("#1C121B"))
    cm.set_source(floor_g)
    cm.rectangle(-120, h * 0.83, w + 240, h * 0.18)
    cm.fill()
    # Rodapé
    cm.set_source_rgb(*hex_to_rgb("#4B3548"))
    cm.rectangle(-120, h * 0.82, w + 240, 22)
    cm.fill()

    # 4. Glow volumétrico entrando pela janela (1/4 res)
    gw, gh = w // GLOW_SCALE, h // GLOW_SCALE
    glow_low = cairo.ImageSurface(cairo.FORMAT_ARGB32, gw, gh)
    cg = cairo.Context(glow_low)
    beam = cairo.LinearGradient(gw * 0.5, gh * 0.14, gw * 0.5, gh * 0.72)
    beam.add_color_stop_rgba(0.0, *hex_to_rgba("#B6D8FF", 0.28))
    beam.add_color_stop_rgba(0.6, *hex_to_rgba("#F49AB8", 0.14))
    beam.add_color_stop_rgba(1.0, *hex_to_rgba("#F5C542", 0.0))
    cg.set_source(beam)
    cg.move_to(gw * 0.35, gh * 0.14)
    cg.line_to(gw * 0.65, gh * 0.14)
    cg.line_to(gw * 0.90, gh * 0.76)
    cg.line_to(gw * 0.10, gh * 0.76)
    cg.close_path()
    cg.fill()

    particulas = [
        _Particula(
            x=rng.uniform(120, w - 120),
            y=rng.uniform(220, h * 0.82),
            r=rng.uniform(2.0, 5.0),
            vx=rng.uniform(-7, 7),
            vy=rng.uniform(-14, -4),
            phase=rng.uniform(0, math.tau),
            color=hex_to_rgb("#FFEFA8") if i % 3 else hex_to_rgb("#F49AB8"),
        )
        for i in range(24)
    ]

    return _CenarioCache(
        sky=sky,
        far=far,
        mid=mid,
        glow_low=glow_low,
        vignette=_make_vignette(w, h),
        particulas=particulas,
    )


def _build_biblioteca_antiga(w: int, h: int) -> _CenarioCache:
    rng = random.Random(303)

    # 1. Fundo quente de madeira/âmbar escuro
    sky = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(sky)
    g = cairo.LinearGradient(0, 0, 0, h)
    g.add_color_stop_rgb(0.0, *hex_to_rgb("#1B120C"))
    g.add_color_stop_rgb(0.5, *hex_to_rgb("#2C1D13"))
    g.add_color_stop_rgb(1.0, *hex_to_rgb("#140D08"))
    c.set_source(g)
    c.paint()

    # 2. Camada distante: prateleiras e lombadas de livros
    far = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 160, h)
    cf = cairo.Context(far)
    cf.translate(80, 0)
    book_palette = ("#5C2A2A", "#2B4659", "#4D3B63", "#5E4926", "#2F4F3E")
    for sy in range(220, int(h * 0.80), 150):
        # Prateleira
        cf.set_source_rgb(*hex_to_rgb("#3E2818"))
        cf.rectangle(-80, sy + 115, w + 160, 22)
        cf.fill()
        # Livros
        bx = -60.0
        while bx < w + 60:
            bw = rng.uniform(22, 42)
            bh = rng.uniform(76, 108)
            cf.set_source_rgba(*hex_to_rgba(rng.choice(book_palette), 0.72))
            rounded_rect(cf, bx, sy + 115 - bh, bw - 3, bh, 4)
            cf.fill()
            bx += bw

    # 3. Camada intermediária: arcos de madeira laterais + chão de pedra
    mid = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 200, h)
    cm = cairo.Context(mid)
    cm.translate(100, 0)
    cm.set_source_rgb(*hex_to_rgb("#21140C"))
    cm.rectangle(-100, 0, 145, h)
    cm.rectangle(w - 45, 0, 145, h)
    cm.fill()
    # Piso
    fg = cairo.LinearGradient(0, h * 0.83, 0, h)
    fg.add_color_stop_rgb(0.0, *hex_to_rgb("#2F2118"))
    fg.add_color_stop_rgb(1.0, *hex_to_rgb("#120C08"))
    cm.set_source(fg)
    cm.rectangle(-120, h * 0.84, w + 240, h * 0.17)
    cm.fill()

    # 4. Glow quente de velas flutuantes (1/4 res)
    gw, gh = w // GLOW_SCALE, h // GLOW_SCALE
    glow_low = cairo.ImageSurface(cairo.FORMAT_ARGB32, gw, gh)
    cg = cairo.Context(glow_low)
    for cx, cy in ((gw * 0.22, gh * 0.22), (gw * 0.78, gh * 0.25), (gw * 0.5, gh * 0.42)):
        rg = cairo.RadialGradient(cx, cy, 4, cx, cy, 95)
        rg.add_color_stop_rgba(0.0, *hex_to_rgba("#FFB84D", 0.34))
        rg.add_color_stop_rgba(1.0, *hex_to_rgba("#FFB84D", 0.0))
        cg.set_source(rg)
        cg.arc(cx, cy, 95, 0, math.tau)
        cg.fill()

    particulas = [
        _Particula(
            x=rng.uniform(70, w - 70),
            y=rng.uniform(140, h * 0.84),
            r=rng.uniform(2.5, 5.5),
            vx=rng.uniform(-9, 9),
            vy=rng.uniform(-16, -5),
            phase=rng.uniform(0, math.tau),
            color=hex_to_rgb("#F5C542"),
        )
        for i in range(26)
    ]

    return _CenarioCache(
        sky=sky,
        far=far,
        mid=mid,
        glow_low=glow_low,
        vignette=_make_vignette(w, h),
        particulas=particulas,
    )


def _build_campo_energia(w: int, h: int) -> _CenarioCache:
    rng = random.Random(707)

    # 1. Fundo dramático índigo/esmeralda escuro
    sky = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(sky)
    g = cairo.LinearGradient(0, 0, 0, h)
    g.add_color_stop_rgb(0.0, *hex_to_rgb("#070F1B"))
    g.add_color_stop_rgb(0.48, *hex_to_rgb("#0E2033"))
    g.add_color_stop_rgb(0.82, *hex_to_rgb("#1A1330"))
    g.add_color_stop_rgb(1.0, *hex_to_rgb("#090A14"))
    c.set_source(g)
    c.paint()

    # 2. Camada distante: anéis arcanos concêntricos e linhas de grade
    far = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 160, h)
    cf = cairo.Context(far)
    cf.translate(80, 0)
    cx, cy = w * 0.5, h * 0.37
    for idx, radius in enumerate((170, 255, 345, 440)):
        cf.set_source_rgba(*hex_to_rgba("#3FD0E8" if idx % 2 == 0 else "#F5C542", 0.16))
        cf.set_line_width(3.0 if idx % 2 == 0 else 2.0)
        cf.arc(cx, cy, radius, 0, math.tau)
        cf.stroke()

    # 3. Camada intermediária: pilares de cristal/pedra + chão reflexivo
    mid = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 200, h)
    cm = cairo.Context(mid)
    cm.translate(100, 0)
    cm.set_source_rgba(*hex_to_rgba("#121D33", 0.88))
    for px, pw, ph in ((-40, 110, 560), (960, 120, 620)):
        cm.rectangle(px, h * 0.84 - ph, pw, ph)
        cm.fill()
    fg = cairo.LinearGradient(0, h * 0.84, 0, h)
    fg.add_color_stop_rgb(0.0, *hex_to_rgb("#182540"))
    fg.add_color_stop_rgb(1.0, *hex_to_rgb("#090D1A"))
    cm.set_source(fg)
    cm.rectangle(-120, h * 0.84, w + 240, h * 0.17)
    cm.fill()

    # 4. Glow de colisão de energia (verde/ciano à esquerda, dourado/rosa ao centro)
    gw, gh = w // GLOW_SCALE, h // GLOW_SCALE
    glow_low = cairo.ImageSurface(cairo.FORMAT_ARGB32, gw, gh)
    cg = cairo.Context(glow_low)
    g1 = cairo.RadialGradient(gw * 0.28, gh * 0.36, 8, gw * 0.28, gh * 0.36, 120)
    g1.add_color_stop_rgba(0.0, *hex_to_rgba("#4AF29B", 0.32))
    g1.add_color_stop_rgba(1.0, *hex_to_rgba("#4AF29B", 0.0))
    cg.set_source(g1)
    cg.paint()
    g2 = cairo.RadialGradient(gw * 0.68, gh * 0.38, 8, gw * 0.68, gh * 0.38, 125)
    g2.add_color_stop_rgba(0.0, *hex_to_rgba("#F49AB8", 0.30))
    g2.add_color_stop_rgba(1.0, *hex_to_rgba("#F49AB8", 0.0))
    cg.set_source(g2)
    cg.paint()

    particulas = [
        _Particula(
            x=rng.uniform(40, w - 40),
            y=rng.uniform(160, h * 0.82),
            r=rng.uniform(3.0, 6.5),
            vx=rng.uniform(-35, 35),
            vy=rng.uniform(-32, -10),
            phase=rng.uniform(0, math.tau),
            color=hex_to_rgb("#4AF29B") if i % 3 == 0 else hex_to_rgb("#F5C542"),
        )
        for i in range(32)
    ]

    return _CenarioCache(
        sky=sky,
        far=far,
        mid=mid,
        glow_low=glow_low,
        vignette=_make_vignette(w, h),
        particulas=particulas,
    )


def _build_espaco_sideral(w: int, h: int) -> _CenarioCache:
    rng = random.Random(909)

    sky = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(sky)
    g = cairo.LinearGradient(0, 0, 0, h)
    g.add_color_stop_rgb(0.0, *hex_to_rgb("#050817"))
    g.add_color_stop_rgb(0.48, *hex_to_rgb("#111A45"))
    g.add_color_stop_rgb(1.0, *hex_to_rgb("#07101F"))
    c.set_source(g)
    c.paint()
    for cx, cy, cr in ((w * 0.72, h * 0.20, 150), (w * 0.18, h * 0.34, 92)):
        grad = cairo.RadialGradient(cx, cy, 10, cx, cy, cr)
        grad.add_color_stop_rgba(0.0, *hex_to_rgba("#F49AB8", 0.28))
        grad.add_color_stop_rgba(1.0, *hex_to_rgba("#3FD0E8", 0.0))
        c.set_source(grad)
        c.arc(cx, cy, cr, 0, math.tau)
        c.fill()

    far = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 160, h)
    cf = cairo.Context(far)
    cf.translate(80, 0)
    for i in range(90):
        px = rng.uniform(0, w)
        py = rng.uniform(80, h * 0.72)
        rr = rng.uniform(1.5, 4.5)
        cf.set_source_rgba(*hex_to_rgba("#FFFFFF", rng.uniform(0.35, 0.95)))
        cf.arc(px, py, rr, 0, math.tau)
        cf.fill()

    mid = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 200, h)
    cm = cairo.Context(mid)
    cm.translate(100, 0)
    cm.set_source_rgb(*hex_to_rgb("#26345F"))
    cm.arc(w * 0.5, h * 0.68, 230, 0, math.tau)
    cm.fill()
    cm.set_source_rgb(*hex_to_rgb("#1A2448"))
    cm.arc(w * 0.5, h * 0.68, 188, 0, math.tau)
    cm.fill()
    fg = cairo.LinearGradient(0, h * 0.82, 0, h)
    fg.add_color_stop_rgb(0.0, *hex_to_rgb("#10172F"))
    fg.add_color_stop_rgb(1.0, *hex_to_rgb("#050817"))
    cm.set_source(fg)
    cm.rectangle(-120, h * 0.82, w + 240, h * 0.18)
    cm.fill()

    gw, gh = w // GLOW_SCALE, h // GLOW_SCALE
    glow_low = cairo.ImageSurface(cairo.FORMAT_ARGB32, gw, gh)
    cg = cairo.Context(glow_low)
    for cx, cy, col in ((gw * 0.30, gh * 0.30, "#3FD0E8"), (gw * 0.72, gh * 0.22, "#F49AB8")):
        grad = cairo.RadialGradient(cx, cy, 8, cx, cy, 100)
        grad.add_color_stop_rgba(0.0, *hex_to_rgba(col, 0.28))
        grad.add_color_stop_rgba(1.0, *hex_to_rgba(col, 0.0))
        cg.set_source(grad)
        cg.paint()

    particulas = [
        _Particula(
            x=rng.uniform(20, w - 20),
            y=rng.uniform(100, h * 0.80),
            r=rng.uniform(2.0, 5.5),
            vx=rng.uniform(-12, 12),
            vy=rng.uniform(-28, -8),
            phase=rng.uniform(0, math.tau),
            color=hex_to_rgb("#FFFFFF") if i % 4 else hex_to_rgb("#3FD0E8"),
        )
        for i in range(42)
    ]
    return _CenarioCache(
        sky=sky,
        far=far,
        mid=mid,
        glow_low=glow_low,
        vignette=_make_vignette(w, h),
        particulas=particulas,
    )


def _get_cache(tipo: CenarioTipo, w: int, h: int) -> _CenarioCache:
    key = (tipo, w, h)
    if key in _CACHE:
        return _CACHE[key]
    if tipo in ("noite_magica", "ceu_estrelado"):
        built = _build_noite_magica(w, h)
    elif tipo == "quarto_encantado":
        built = _build_quarto_encantado(w, h)
    elif tipo == "biblioteca_antiga":
        built = _build_biblioteca_antiga(w, h)
    elif tipo == "espaco_sideral":
        built = _build_espaco_sideral(w, h)
    else:  # campo_energia, laboratorio
        built = _build_campo_energia(w, h)
    _CACHE[key] = built
    return built


def desenhar_cenario(
    ctx: cairo.Context,
    tipo: CenarioTipo,
    t: float,
    cam_pan_x: float = 0.0,
    w: int = WIDTH,
    h: int = HEIGHT,
) -> None:
    """Desenha o cenário com 3+ camadas em parallax, glow em baixa resolução e partículas animadas."""
    cache = _get_cache(tipo, w, h)

    # 1. Céu / fundo base (parallax 0.0)
    ctx.set_source_surface(cache.sky, 0, 0)
    ctx.paint()

    # 2. Camada distante (parallax suave 0.35 + respiração sutil)
    far_dx = -80.0 - cam_pan_x * 0.35 + math.sin(t * 0.45) * 8.0
    ctx.set_source_surface(cache.far, far_dx, 0)
    ctx.paint()

    # 3. Camada de brilho/atmosfera em 1/4 da resolução escalada com BILINEAR
    ctx.save()
    pat = cairo.SurfacePattern(cache.glow_low)
    pat.set_filter(cairo.FILTER_BILINEAR)
    ctx.scale(GLOW_SCALE, GLOW_SCALE)
    ctx.set_source(pat)
    pulse = 0.85 + 0.15 * math.sin(t * 2.2)
    ctx.paint_with_alpha(pulse)
    ctx.restore()

    # 4. Camada intermediária (parallax 0.75)
    mid_dx = -100.0 - cam_pan_x * 0.75 + math.sin(t * 0.45) * 14.0
    ctx.set_source_surface(cache.mid, mid_dx, 0)
    ctx.paint()

    # 5. Partículas ambiente animadas
    desenhar_particulas_cenario(ctx, tipo, t, w=w, h=h)


def desenhar_particulas_cenario(
    ctx: cairo.Context,
    tipo: CenarioTipo,
    t: float,
    w: int = WIDTH,
    h: int = HEIGHT,
    alpha_escala: float = 1.0,
) -> None:
    """Desenha só as partículas do cenário base (usado sobre fundos gerados por imagem)."""
    cache = _get_cache(tipo, w, h)
    ctx.save()
    for p in cache.particulas:
        px = (p.x + p.vx * t + math.sin(t * 1.4 + p.phase) * 18.0) % w
        py = (p.y + p.vy * t) % (h * 0.86)
        alpha = (0.25 + 0.65 * (0.5 + 0.5 * math.sin(t * 3.0 + p.phase))) * alpha_escala
        ctx.set_source_rgba(p.color[0], p.color[1], p.color[2], alpha * 0.30)
        ctx.arc(px, py, p.r * 2.4, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(p.color[0], p.color[1], p.color[2], alpha)
        ctx.arc(px, py, p.r, 0, math.tau)
        ctx.fill()
    ctx.restore()


def desenhar_vinheta(ctx: cairo.Context, tipo: CenarioTipo, w: int = WIDTH, h: int = HEIGHT) -> None:
    """Aplica a vinheta cinematográfica pré-calculada por cima do cenário."""
    cache = _get_cache(tipo, w, h)
    ctx.set_source_surface(cache.vignette, 0, 0)
    ctx.paint()
