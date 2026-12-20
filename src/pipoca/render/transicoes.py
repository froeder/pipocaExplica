"""Transições animadas de saída e entrada de cenas (compatíveis com render paralelo por cena)."""

from __future__ import annotations

import math
from typing import Callable

from pipoca.render.cairo_compat import cairo, hex_to_rgb, hex_to_rgba
from pipoca.render.easing import clamp, ease_in_cubic, ease_in_out_cubic, ease_out_cubic
from pipoca.schema.roteiro import TransicaoTipo


def _trans_corte(ctx: cairo.Context, p: float, w: int, h: int, entrando: bool) -> None:
    return


def _trans_varredura(ctx: cairo.Context, p: float, w: int, h: int, entrando: bool) -> None:
    """Varredura diagonal luminosa com faixas amarela, ciano e escura."""
    u = ease_in_out_cubic(p)
    ctx.save()
    if not entrando:
        # Faixa entra da direita para cobrir toda a tela
        edge = w * (1.25 - 1.65 * u)
    else:
        # Faixa sai pela esquerda revelando a nova cena
        edge = w * (0.0 - 1.55 * u)

    slant = 240.0
    # Bloco escuro principal
    ctx.new_path()
    ctx.move_to(edge + 120.0, 0)
    ctx.line_to(w + 400.0, 0)
    ctx.line_to(w + 400.0, h)
    ctx.line_to(edge + 120.0 - slant, h)
    ctx.close_path()
    ctx.set_source_rgb(*hex_to_rgb("#0B0D12"))
    ctx.fill()

    # Faixa amarela da Pipoca na borda
    ctx.new_path()
    ctx.move_to(edge + 60.0, 0)
    ctx.line_to(edge + 128.0, 0)
    ctx.line_to(edge + 128.0 - slant, h)
    ctx.line_to(edge + 60.0 - slant, h)
    ctx.close_path()
    ctx.set_source_rgb(*hex_to_rgb("#F5C542"))
    ctx.fill()

    # Filete ciano brilhante
    ctx.new_path()
    ctx.move_to(edge + 24.0, 0)
    ctx.line_to(edge + 60.0, 0)
    ctx.line_to(edge + 60.0 - slant, h)
    ctx.line_to(edge + 24.0 - slant, h)
    ctx.close_path()
    ctx.set_source_rgb(*hex_to_rgb("#3FD0E8"))
    ctx.fill()
    ctx.restore()


def _trans_flash(ctx: cairo.Context, p: float, w: int, h: int, entrando: bool) -> None:
    """Clarão suave dourado/branco estilo feitiço."""
    alpha = ease_in_cubic(p) if not entrando else (1.0 - ease_out_cubic(p))
    ctx.save()
    ctx.set_source_rgba(1.0, 0.97, 0.86, clamp(alpha * 0.96))
    ctx.paint()
    ctx.restore()


def _trans_zoom_flash(ctx: cairo.Context, p: float, w: int, h: int, entrando: bool) -> None:
    """Anéis de velocidade + clarão brilhante no pico da transição."""
    u = ease_in_cubic(p) if not entrando else (1.0 - ease_out_cubic(p))
    ctx.save()
    # Linhas radiais de velocidade
    cx, cy = w * 0.5, h * 0.5
    ctx.set_source_rgba(*hex_to_rgba("#3FD0E8", u * 0.45))
    ctx.set_line_width(6.0)
    for i in range(16):
        ang = i * (math.tau / 16.0)
        r0 = 260.0 + (1.0 - u) * 320.0
        r1 = 1150.0
        ctx.move_to(cx + math.cos(ang) * r0, cy + math.sin(ang) * r0)
        ctx.line_to(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1)
    ctx.stroke()
    # Flash branco/dourado
    ctx.set_source_rgba(1.0, 0.96, 0.84, clamp(u * 0.98))
    ctx.paint()
    ctx.restore()


def _trans_pagina_virando(ctx: cairo.Context, p: float, w: int, h: int, entrando: bool) -> None:
    """Simulação de página virando da direita para a esquerda com dobra sombreada."""
    u = ease_in_out_cubic(p)
    ctx.save()
    fold_x = w * (1.0 - u) if not entrando else w * (1.0 - u)
    if not entrando:
        # Área já virada (escurecida)
        ctx.set_source_rgb(*hex_to_rgb("#14101C"))
        ctx.rectangle(fold_x, 0, w - fold_x + 4, h)
        ctx.fill()
    else:
        # Página saindo pela esquerda
        fold_x = w * (1.0 - u)
        ctx.set_source_rgb(*hex_to_rgb("#14101C"))
        ctx.rectangle(0, 0, fold_x, h)
        ctx.fill()

    # Sombra + brilho da dobra da página
    grad = cairo.LinearGradient(fold_x - 85.0, 0, fold_x + 65.0, 0)
    grad.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.0)
    grad.add_color_stop_rgba(0.45, 0.0, 0.0, 0.0, 0.55)
    grad.add_color_stop_rgba(0.55, 1.0, 0.95, 0.82, 0.85)
    grad.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
    ctx.set_source(grad)
    ctx.rectangle(fold_x - 85.0, 0, 150.0, h)
    ctx.fill()
    ctx.restore()


def _trans_pipoca_puxa(ctx: cairo.Context, p: float, w: int, h: int, entrando: bool) -> None:
    """Cortina elástica amarela puxada horizontalmente como se a Pipoca estivesse trocando o quadro."""
    u = ease_in_out_cubic(p)
    ctx.save()
    if not entrando:
        x_edge = w * (1.0 - u)
        ctx.set_source_rgb(*hex_to_rgb("#0B0D12"))
        ctx.rectangle(x_edge, 0, w - x_edge + 4, h)
        ctx.fill()
        # Barra de puxar amarela
        ctx.set_source_rgb(*hex_to_rgb("#F5C542"))
        ctx.rectangle(x_edge - 24.0, 0, 28.0, h)
        ctx.fill()
        # Alça circular
        ctx.arc(x_edge - 10.0, h * 0.62, 30.0, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgb(*hex_to_rgb("#C3921A"))
        ctx.arc(x_edge - 10.0, h * 0.62, 14.0, 0, math.tau)
        ctx.fill()
    else:
        x_edge = w * (1.0 - u)
        ctx.set_source_rgb(*hex_to_rgb("#0B0D12"))
        ctx.rectangle(0, 0, x_edge, h)
        ctx.fill()
        ctx.set_source_rgb(*hex_to_rgb("#F5C542"))
        ctx.rectangle(x_edge - 4.0, 0, 28.0, h)
        ctx.fill()
    ctx.restore()


TRANSICOES_REGISTRY: dict[TransicaoTipo, Callable[[cairo.Context, float, int, int, bool], None]] = {
    "corte": _trans_corte,
    "varredura": _trans_varredura,
    "zoom_flash": _trans_zoom_flash,
    "flash": _trans_flash,
    "pagina_virando": _trans_pagina_virando,
    "pipoca_puxa": _trans_pipoca_puxa,
}


def aplicar_transicao(
    ctx: cairo.Context,
    tipo: TransicaoTipo,
    progresso: float,
    w: int = 1080,
    h: int = 1920,
    entrando: bool = False,
) -> None:
    """Aplica o efeito visual de transição (progresso 0..1)."""
    fn = TRANSICOES_REGISTRY[tipo]
    fn(ctx, clamp(progresso), w, h, entrando)
