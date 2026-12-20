"""Elementos de cenário do Diretor de animação: SVGs por camada, com parallax e movimento leve.

Cada SVG é rasterizado uma única vez (cache por SVG + tamanho) e depois só é colado no quadro,
para o custo por quadro ficar baixo mesmo com 8 elementos na cena.
"""

from __future__ import annotations

import math
import re
import unicodedata
from functools import lru_cache

from pipoca.render.cairo_compat import cairo
from pipoca.schema.roteiro import CamadaCenario, Cena, ElementoCenario

WIDTH = 1080
HEIGHT = 1920
TAMANHO_BASE = 260.0

# Deslocamento de cada camada com o pan da câmera, na mesma convenção de `cenarios.py`
# (camada distante 0.35, intermediária 0.75); a frente anda no sentido oposto e dá profundidade.
PARALLAX: dict[str, float] = {"fundo": 0.35, "meio": 0.75, "frente": -0.25}


@lru_cache(maxsize=96)
def _rasterizar(svg: str, lado_px: int, espelhar: bool, escurecer: float = 0.0) -> cairo.ImageSurface | None:
    from pipoca.render.svg_draw import desenhar_svg

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, lado_px, lado_px)
    ctx = cairo.Context(surf)
    ctx.translate(lado_px / 2.0, lado_px / 2.0)
    if espelhar:
        ctx.scale(-1.0, 1.0)
    if not desenhar_svg(ctx, svg, tamanho=float(lado_px)):
        return None
    if escurecer > 0.0:
        # Tinge o desenho de azul-noite só onde há pixels: o fundo recua e não briga com o palco
        ctx.identity_matrix()
        ctx.set_operator(cairo.OPERATOR_ATOP)
        ctx.set_source_rgba(0.04, 0.06, 0.14, escurecer)
        ctx.paint()
    surf.flush()
    return surf


def _movimento(el: ElementoCenario, t: float, fase: float) -> tuple[float, float, float, float, float]:
    """Retorna (dx, dy, rotação, escala_extra, alpha_extra)."""
    a = el.animacao
    if a == "flutuar":
        return 0.0, math.sin(t * 1.6 + fase) * 12.0, 0.0, 1.0, 1.0
    if a == "balancar":
        return 0.0, 0.0, math.sin(t * 1.3 + fase) * 0.06, 1.0, 1.0
    if a == "pulso":
        return 0.0, 0.0, 0.0, 1.0 + 0.05 * math.sin(t * 3.0 + fase), 1.0
    if a == "piscar":
        return 0.0, 0.0, 0.0, 1.0, 0.65 + 0.35 * (0.5 + 0.5 * math.sin(t * 4.0 + fase))
    if a == "girar":
        return 0.0, 0.0, t * 0.5 + fase, 1.0, 1.0
    if a == "deriva":
        return math.sin(t * 0.35 + fase) * 40.0, 0.0, 0.0, 1.0, 1.0
    return 0.0, 0.0, 0.0, 1.0, 1.0


def desenhar_elementos(ctx: cairo.Context, cena: Cena, t: float, camada: CamadaCenario, cam_pan_x: float = 0.0) -> None:
    for i, el in enumerate(cena.elementos_cenario):
        if el.camada != camada or not el.svg:
            continue
        lado = max(16, int(round(TAMANHO_BASE * el.escala)))
        surf = _rasterizar(el.svg, lado, el.espelhar, 0.45 if camada == "fundo" else 0.0)
        if surf is None:
            continue
        fase = i * 1.7
        dx, dy, rot, esc, alpha = _movimento(el, t, fase)
        cx = el.x * WIDTH - cam_pan_x * PARALLAX[camada] + dx
        cy = el.y * HEIGHT + dy
        entrada = min(1.0, t / 0.35)  # surge suave junto com a cena
        ctx.save()
        ctx.translate(cx, cy)
        if rot:
            ctx.rotate(rot)
        if esc != 1.0:
            ctx.scale(esc, esc)
        ctx.set_source_surface(surf, -lado / 2.0, -lado / 2.0)
        ctx.paint_with_alpha(el.opacidade * alpha * entrada)
        ctx.restore()


def _normalizar(palavra: str) -> str:
    s = unicodedata.normalize("NFKD", palavra.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", s)


def resolver_gatilhos(cena: Cena) -> Cena:
    """Usa a palavra_gatilho de cada objeto para fazê-lo surgir junto com a fala real."""
    if not cena.palavras_tempo or not any(o.palavra_gatilho for o in cena.objetos):
        return cena
    palavras = [(_normalizar(p.palavra), p.inicio) for p in cena.palavras_tempo]
    novos = []
    for obj in cena.objetos:
        alvo = _normalizar(obj.palavra_gatilho or "")
        inicio = obj.inicio
        if alvo:
            achado = next((ini for w, ini in palavras if w == alvo), None)
            if achado is None and len(alvo) >= 4:
                achado = next((ini for w, ini in palavras if w.startswith(alvo) or (alvo.startswith(w) and len(w) >= 4)), None)
            if achado is not None:
                inicio = max(0.0, achado - 0.15)
        novos.append(obj.model_copy(update={"inicio": inicio}) if inicio != obj.inicio else obj)
    return cena.model_copy(update={"objetos": novos})


__all__ = ["desenhar_elementos", "resolver_gatilhos"]
