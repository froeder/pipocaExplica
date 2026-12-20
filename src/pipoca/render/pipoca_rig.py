"""Rig vetorial em camadas da mascote Pipoca ("A Telinha") e exportação RGB565 para ESP32.

Fiel aos PNGs de referência em assets/pipoca/:
- Corpo amarelo #F5C542 com borda #C3921A, 4 rebites nos cantos e fenda inferior.
- Tela #0B0D12, olhos e boca ciano #3FD0E8, bochechas #F49AB8, pernas #5A6074, LED rosa.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

from pipoca.render.cairo_compat import cairo, hex_to_rgb, hex_to_rgba, rounded_rect
from pipoca.render.easing import (
    clamp,
    ease_in_out_cubic,
    ease_out_back,
    jump_arc_with_anticipation,
    lerp,
    squash_stretch_factors,
)
from pipoca.schema.roteiro import AcaoPipoca, Expressao, Fantasia

# Paleta oficial da Pipoca
COR_CORPO = "#F5C542"
COR_CORPO_LUZ = "#FCE07A"
COR_BORDA = "#C3921A"
COR_TELA = "#0B0D12"
COR_CIANO = "#3FD0E8"
COR_ROSA = "#F49AB8"
COR_PERNAS = "#5A6074"
COR_PERNAS_SOMBRA = "#434859"
COR_BRANCO = "#FFFFFF"

EXPRESSOES: tuple[Expressao, ...] = (
    "feliz",
    "explicando",
    "surpresa",
    "pensando",
    "rindo",
    "sonolenta",
    "triste",
    "brava",
)

FANTASIAS: tuple[Fantasia, ...] = (
    "nenhuma",
    "bruxinha",
    "cientista",
    "detetive",
    "pirata",
    "astronauta",
    "chef",
    "explorador",
)


@dataclass
class PipocaPose:
    """Estado interpolado do rig da Pipoca em um instante t."""

    x: float = 540.0
    ground_y: float = 1715.0
    offset_y: float = 0.0
    scale: float = 1.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    tilt_rad: float = 0.0
    expressao: Expressao = "explicando"
    fantasia: Fantasia = "nenhuma"
    abertura_boca: float = 0.0
    piscando: bool = False
    walk_phase: float = 0.0
    walking: bool = False
    antenna_sway: float = 0.0
    left_arm_mode: str = "down"
    right_arm_mode: str = "wave"
    arm_phase: float = 0.0
    held_object: str | None = None


def calcular_pose_pipoca(
    t: float,
    duracao_cena: float,
    base_x: float,
    ground_y: float,
    expressao_base: Expressao,
    fantasia: Fantasia,
    acoes: list[AcaoPipoca],
    falando: bool = True,
    escala_base: float = 1.0,
    abertura_boca_override: float | None = None,
) -> PipocaPose:
    """Computa a pose animada da Pipoca combinando idle + ações da cena."""
    # Respiração idle suave com squash & stretch sutil
    breath = math.sin(t * 3.1)
    sx, sy = squash_stretch_factors(breath * 0.018)

    # Piscada natural a cada ~3.4 s
    blink_cycle = t % 3.4
    piscando = 3.18 < blink_cycle < 3.31

    # Fala sincronizada com amplitude/transcrição real quando disponível; senão procedural
    if abertura_boca_override is not None:
        abertura_boca = clamp(abertura_boca_override, 0.0, 1.0)
        esta_falando = abertura_boca > 0.05
    elif falando:
        mouth_wave = 0.5 + 0.5 * math.sin(t * 17.5) * math.cos(t * 7.3)
        abertura_boca = clamp(mouth_wave * 0.85, 0.05, 1.0)
        esta_falando = True
    else:
        abertura_boca = 0.0
        esta_falando = False

    pose = PipocaPose(
        x=base_x,
        ground_y=ground_y,
        offset_y=0.0,
        scale=escala_base,
        scale_x=sx,
        scale_y=sy,
        tilt_rad=math.sin(t * 1.9) * 0.02,
        expressao=expressao_base,
        fantasia=fantasia,
        abertura_boca=abertura_boca,
        piscando=piscando,
        antenna_sway=math.sin(t * 3.1 - 0.5) * 0.08,
        left_arm_mode="down",
        right_arm_mode="explain" if esta_falando else "down",
        arm_phase=t * 3.5,
    )

    for acao in acoes:
        a_ini = acao.inicio
        a_fim = acao.inicio + acao.duracao
        if t < a_ini:
            if acao.tipo == "entrar_andando":
                # Ainda fora da tela antes de começar a entrar
                pose.x = -240.0
            continue
        if t > a_fim:
            if acao.tipo == "sair_andando":
                pose.x = 1320.0
            continue

        u = clamp((t - a_ini) / max(0.001, acao.duracao))
        if acao.expressao is not None:
            pose.expressao = acao.expressao

        if acao.tipo == "entrar_andando":
            eased = ease_out_back(u, overshoot=0.55)
            pose.x = lerp(-210.0, base_x, clamp(eased, 0.0, 1.05))
            pose.walking = u < 0.96
            pose.walk_phase = (t - a_ini) * 11.0
            step_bob = abs(math.sin(pose.walk_phase))
            pose.offset_y = -step_bob * 14.0
            wsx, wsy = squash_stretch_factors(step_bob * 0.05)
            pose.scale_x *= wsx
            pose.scale_y *= wsy
            pose.tilt_rad = math.sin(pose.walk_phase) * 0.055 + 0.04 * (1.0 - u)
            pose.antenna_sway = -0.22 * (1.0 - u) + math.sin(pose.walk_phase) * 0.14
            pose.left_arm_mode = "walk"
            pose.right_arm_mode = "walk"

        elif acao.tipo == "sair_andando":
            eased = ease_in_out_cubic(u)
            pose.x = lerp(base_x, 1300.0, eased)
            pose.walking = True
            pose.walk_phase = (t - a_ini) * 11.0
            pose.offset_y = -abs(math.sin(pose.walk_phase)) * 14.0
            pose.tilt_rad = 0.06
            pose.left_arm_mode = "walk"
            pose.right_arm_mode = "walk"

        elif acao.tipo == "pular":
            oy, jsx, jsy = jump_arc_with_anticipation(u, height=115.0)
            pose.offset_y += oy
            pose.scale_x *= jsx
            pose.scale_y *= jsy
            pose.antenna_sway += (oy / 115.0) * 0.25
            pose.left_arm_mode = "up"
            pose.right_arm_mode = "up"

        elif acao.tipo == "assustar":
            # Antecipação curta + pulo rápido de susto + tremidinha
            oy, jsx, jsy = jump_arc_with_anticipation(u, height=90.0)
            shake = math.sin(u * 42.0) * (1.0 - u) * 14.0
            pose.x += shake
            pose.offset_y += oy
            pose.scale_x *= jsx
            pose.scale_y *= jsy
            pose.tilt_rad += math.sin(u * 35.0) * (1.0 - u) * 0.09
            pose.antenna_sway += math.sin(u * 40.0) * 0.35
            pose.left_arm_mode = "shock"
            pose.right_arm_mode = "shock"
            if acao.expressao is None:
                pose.expressao = "surpresa"

        elif acao.tipo == "apontar_cima":
            pose.right_arm_mode = "point_up"
            pose.left_arm_mode = "down"
            pose.tilt_rad -= 0.04 * math.sin(u * math.pi)

        elif acao.tipo == "apontar_esquerda":
            pose.left_arm_mode = "point_left"
            pose.right_arm_mode = "down"
            pose.tilt_rad -= 0.05 * math.sin(u * math.pi)

        elif acao.tipo == "apontar_direita":
            pose.right_arm_mode = "point_right"
            pose.left_arm_mode = "down"
            pose.tilt_rad += 0.05 * math.sin(u * math.pi)

        elif acao.tipo == "acenar":
            pose.right_arm_mode = "wave"
            pose.left_arm_mode = "down"
            pose.arm_phase = (t - a_ini) * 10.5
            pose.tilt_rad = math.sin(pose.arm_phase * 0.5) * 0.04

        elif acao.tipo == "pensar":
            pose.right_arm_mode = "chin"
            pose.left_arm_mode = "down"
            pose.tilt_rad = -0.06 * math.sin(min(1.0, u * 2.5) * math.pi * 0.5)
            if acao.expressao is None:
                pose.expressao = "pensando"

        elif acao.tipo == "segurar_objeto":
            pose.right_arm_mode = "hold"
            pose.left_arm_mode = "down"
            pose.held_object = acao.objeto

        elif acao.tipo == "comemorar":
            # Dois pulinhos alegres
            sub_u = (u * 2.0) % 1.0
            oy, jsx, jsy = jump_arc_with_anticipation(sub_u, height=75.0)
            pose.offset_y += oy
            pose.scale_x *= jsx
            pose.scale_y *= jsy
            pose.left_arm_mode = "up"
            pose.right_arm_mode = "up"
            pose.arm_phase = (t - a_ini) * 12.0

        elif acao.tipo == "puxar_cena":
            pose.right_arm_mode = "point_right"
            pose.tilt_rad = -0.10 * math.sin(u * math.pi)
            pose.x -= 40.0 * ease_in_out_cubic(u)

    return pose


def desenhar_rosto_pipoca(
    ctx: cairo.Context,
    cx: float,
    cy: float,
    sw: float,
    sh: float,
    expressao: Expressao = "feliz",
    abertura_boca: float = 0.0,
    piscando: bool = False,
) -> None:
    """Desenha apenas o rosto da Pipoca dentro de um retângulo de tela (sw x sh) centrado em (cx, cy).

    Reutilizado tanto no rig principal (1080x1920) quanto na exportação 160x120 RGB565 para ESP32.
    """
    ctx.save()
    ctx.translate(cx, cy)
    # Normaliza para espaço de tela 250x190
    ctx.scale(sw / 250.0, sh / 190.0)

    eye_x = 48.0
    eye_y = -10.0
    cheek_x = 76.0
    cheek_y = 14.0
    mouth_y = 26.0

    # Bochechas rosas (sempre presentes, levemente mais fortes quando rindo/feliz)
    cheek_alpha = 0.95 if expressao in ("feliz", "rindo") else 0.85
    ctx.set_source_rgba(*hex_to_rgba(COR_ROSA, cheek_alpha))
    for sign in (-1.0, 1.0):
        ctx.save()
        ctx.translate(sign * cheek_x, cheek_y)
        ctx.scale(14.5, 7.5)
        ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
        ctx.restore()
        ctx.fill()

    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)

    def _glow_stroke(width: float) -> None:
        # Halo ciano suave + traço principal nítido
        ctx.set_source_rgba(*hex_to_rgba(COR_CIANO, 0.22))
        ctx.set_line_width(width + 7.0)
        ctx.stroke_preserve()
        ctx.set_source_rgb(*hex_to_rgb(COR_CIANO))
        ctx.set_line_width(width)
        ctx.stroke()

    def _glow_fill() -> None:
        ctx.set_source_rgba(*hex_to_rgba(COR_CIANO, 0.20))
        ctx.set_line_width(6.0)
        ctx.stroke_preserve()
        ctx.set_source_rgb(*hex_to_rgb(COR_CIANO))
        ctx.fill()

    def _draw_arc_eye(ex: float, ey: float, upward: bool = True) -> None:
        ctx.new_path()
        if upward:
            ctx.arc(ex, ey + 10.0, 22.0, math.pi * 1.15, math.pi * 1.85)
        else:
            ctx.arc(ex, ey - 10.0, 22.0, math.pi * 0.15, math.pi * 0.85)
        _glow_stroke(11.0)

    def _draw_round_eye(ex: float, ey: float, r: float) -> None:
        if piscando:
            ctx.move_to(ex - r, ey)
            ctx.line_to(ex + r, ey)
            _glow_stroke(9.0)
            return
        ctx.new_path()
        ctx.arc(ex, ey, r, 0.0, math.tau)
        _glow_fill()
        # Brilho especular branco no canto superior esquerdo (fiel ao PNG Expressões@1x)
        ctx.set_source_rgb(*hex_to_rgb(COR_BRANCO))
        ctx.arc(ex - r * 0.30, ey - r * 0.30, max(3.5, r * 0.28), 0.0, math.tau)
        ctx.fill()

    # --- OLHOS + EXTRAS POR EXPRESSÃO ---
    if expressao == "feliz":
        _draw_arc_eye(-eye_x, eye_y, upward=True)
        _draw_arc_eye(eye_x, eye_y, upward=True)
        # Sorriso suave em U
        ctx.new_path()
        ctx.arc(0.0, mouth_y - 8.0, 16.0, math.pi * 0.18, math.pi * 0.82)
        _glow_stroke(8.5)

    elif expressao == "explicando":
        _draw_round_eye(-eye_x, eye_y, 15.5)
        _draw_round_eye(eye_x, eye_y, 15.5)
        # Boca falando modulada pela abertura_boca
        rx = lerp(11.0, 16.0, abertura_boca)
        ry = lerp(6.5, 13.0, abertura_boca)
        ctx.save()
        ctx.translate(0.0, mouth_y + 2.0)
        ctx.scale(rx, ry)
        ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
        ctx.restore()
        _glow_fill()

    elif expressao == "surpresa":
        _draw_round_eye(-eye_x, eye_y - 2.0, 20.5)
        _draw_round_eye(eye_x, eye_y - 2.0, 20.5)
        # Boca em "o" vazado
        r_m = lerp(10.5, 14.0, abertura_boca)
        ctx.new_path()
        ctx.arc(0.0, mouth_y + 6.0, r_m, 0.0, math.tau)
        _glow_stroke(7.0)

    elif expressao == "pensando":
        _draw_arc_eye(-eye_x, eye_y, upward=True)
        # Olho direito: barra reta inclinada (sobrancelha/olhar pensativo)
        ctx.new_path()
        ctx.move_to(eye_x - 20.0, eye_y - 2.0)
        ctx.line_to(eye_x + 22.0, eye_y - 9.0)
        _glow_stroke(11.0)
        # Boca reta levemente inclinada
        ctx.new_path()
        ctx.move_to(-14.0, mouth_y + 5.0)
        ctx.line_to(14.0, mouth_y - 1.0)
        _glow_stroke(7.5)
        # Ponto de interrogação amarelo no canto superior direito
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(34.0)
        ctx.set_source_rgb(*hex_to_rgb(COR_CORPO))
        ctx.move_to(82.0, -48.0)
        ctx.show_text("?")

    elif expressao == "rindo":
        _draw_arc_eye(-eye_x, eye_y, upward=True)
        _draw_arc_eye(eye_x, eye_y, upward=True)
        # Boca em D preenchida
        ctx.new_path()
        ctx.move_to(-20.0, mouth_y - 3.0)
        ctx.line_to(20.0, mouth_y - 3.0)
        ctx.arc(0.0, mouth_y - 3.0, 20.0, 0.0, math.pi)
        ctx.close_path()
        _glow_fill()

    elif expressao == "sonolenta":
        _draw_arc_eye(-eye_x, eye_y + 4.0, upward=False)
        _draw_arc_eye(eye_x, eye_y + 4.0, upward=False)
        # Boca horizontal curtinha
        ctx.new_path()
        ctx.move_to(-11.0, mouth_y + 4.0)
        ctx.line_to(11.0, mouth_y + 4.0)
        _glow_stroke(7.0)
        # "z z" cinza-azulado no canto superior direito
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(24.0)
        ctx.set_source_rgba(*hex_to_rgba("#8A93A8", 0.9))
        ctx.move_to(62.0, -46.0)
        ctx.show_text("z")
        ctx.set_font_size(28.0)
        ctx.move_to(82.0, -54.0)
        ctx.show_text("z")

    elif expressao == "triste":
        # Olhos caídos + pequena lágrima brilhante
        for sign in (-1.0, 1.0):
            ex = sign * eye_x
            ctx.new_path()
            ctx.move_to(ex - 16.0 * sign, eye_y - 8.0)
            ctx.line_to(ex + 16.0 * sign, eye_y + 4.0)
            _glow_stroke(9.5)
        # Gotinha de lágrima no olho esquerdo
        ctx.new_path()
        ctx.arc(-eye_x - 10.0, eye_y + 18.0, 5.5, 0.0, math.tau)
        _glow_fill()
        # Boca triste curvada para baixo
        ctx.new_path()
        ctx.arc(0.0, mouth_y + 20.0, 17.0, math.pi * 1.18, math.pi * 1.82)
        _glow_stroke(8.0)

    elif expressao == "brava":
        # Olhos semicerrados com sobrancelhas em V
        _draw_round_eye(-eye_x, eye_y + 4.0, 13.0)
        _draw_round_eye(eye_x, eye_y + 4.0, 13.0)
        # Corte diagonal das sobrancelhas na cor da tela + linha ciano em V
        ctx.new_path()
        ctx.move_to(-eye_x - 18.0, eye_y - 16.0)
        ctx.line_to(-eye_x + 18.0, eye_y - 4.0)
        ctx.move_to(eye_x + 18.0, eye_y - 16.0)
        ctx.line_to(eye_x - 18.0, eye_y - 4.0)
        _glow_stroke(9.0)
        # Boca tensa curvada para baixo
        ctx.new_path()
        ctx.arc(0.0, mouth_y + 19.0, 15.0, math.pi * 1.2, math.pi * 1.8)
        _glow_stroke(8.0)
        # Marca de faísca irritada no canto superior direito
        ctx.set_source_rgb(*hex_to_rgb(COR_ROSA))
        ctx.set_line_width(5.0)
        ctx.move_to(78.0, -60.0)
        ctx.line_to(86.0, -52.0)
        ctx.line_to(94.0, -60.0)
        ctx.move_to(78.0, -40.0)
        ctx.line_to(86.0, -48.0)
        ctx.line_to(94.0, -40.0)
        ctx.stroke()

    ctx.restore()


def _desenhar_braco(
    ctx: cairo.Context,
    lado: Literal["left", "right"],
    modo: str,
    phase: float,
) -> tuple[float, float]:
    """Desenha um braço curvo amarelo com mão redonda e retorna a posição (hx, hy) da mão."""
    sign = -1.0 if lado == "left" else 1.0
    sx = sign * 162.0
    sy = -238.0

    if modo == "wave":
        wiggle = math.sin(phase) * 18.0
        cx, cy = sign * 218.0, -255.0
        hx, hy = sign * (228.0 + wiggle * 0.45), -332.0 + wiggle * 0.5
    elif modo == "point_up":
        cx, cy = sign * 215.0, -290.0
        hx, hy = sign * 195.0, -395.0 + math.sin(phase) * 6.0
    elif modo == "point_left":
        cx, cy = -225.0, -255.0
        hx, hy = -280.0, -278.0 + math.sin(phase) * 5.0
    elif modo == "point_right":
        cx, cy = 225.0, -255.0
        hx, hy = 280.0, -278.0 + math.sin(phase) * 5.0
    elif modo == "up":
        cx, cy = sign * 215.0, -295.0
        hx, hy = sign * 222.0, -368.0 + math.sin(phase) * 10.0
    elif modo == "shock":
        cx, cy = sign * 220.0, -290.0
        hx, hy = sign * 238.0, -352.0
    elif modo == "chin":
        cx, cy = sign * 210.0, -185.0
        hx, hy = sign * 92.0, -155.0
    elif modo == "hold":
        cx, cy = sign * 215.0, -220.0
        hx, hy = sign * 235.0, -295.0
    elif modo == "walk":
        swing = math.sin(phase) * (24.0 if lado == "left" else -24.0)
        cx, cy = sign * 204.0, -205.0 + swing * 0.3
        hx, hy = sign * (212.0 + swing * 0.2), -158.0 + swing
    elif modo == "explain":
        bob = math.sin(phase * 1.2) * 14.0
        cx, cy = sign * 212.0, -238.0
        hx, hy = sign * 226.0, -292.0 + bob
    else:  # "down"
        cx, cy = sign * 206.0, -210.0
        hx, hy = sign * 214.0, -156.0 + math.sin(phase * 0.6) * 4.0

    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    # Contorno sutil dourado escuro para recorte em fundos claros
    ctx.move_to(sx, sy)
    ctx.curve_to(cx, cy, cx, cy, hx, hy)
    ctx.set_source_rgb(*hex_to_rgb(COR_BORDA))
    ctx.set_line_width(25.0)
    ctx.stroke_preserve()
    ctx.set_source_rgb(*hex_to_rgb(COR_CORPO))
    ctx.set_line_width(20.0)
    ctx.stroke()

    # Mão redonda
    ctx.set_source_rgb(*hex_to_rgb(COR_BORDA))
    ctx.arc(hx, hy, 18.0, 0.0, math.tau)
    ctx.fill()
    ctx.set_source_rgb(*hex_to_rgb(COR_CORPO))
    ctx.arc(hx, hy, 15.5, 0.0, math.tau)
    ctx.fill()
    ctx.restore()
    return (hx, hy)


def _desenhar_fantasia(ctx: cairo.Context, fantasia: Fantasia) -> None:
    """Desenha acessórios/fantasias genéricas sobre a cabeça/corpo da Pipoca."""
    if fantasia == "nenhuma":
        return

    ctx.save()
    if fantasia == "bruxinha":
        # Chapéu de bruxinha genérico roxo com aba curva, faixa dourada e estrelinha
        ctx.translate(0.0, -384.0)
        ctx.rotate(-0.07)
        # Aba
        ctx.save()
        ctx.scale(138.0, 26.0)
        ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
        ctx.restore()
        ctx.set_source_rgb(*hex_to_rgb("#3A245E"))
        ctx.fill_preserve()
        ctx.set_source_rgb(*hex_to_rgb("#21123A"))
        ctx.set_line_width(5.0)
        ctx.stroke()
        # Cone do chapéu levemente curvado na ponta
        ctx.new_path()
        ctx.move_to(-78.0, -4.0)
        ctx.curve_to(-52.0, -80.0, -18.0, -125.0, 26.0, -158.0)
        ctx.curve_to(48.0, -142.0, 56.0, -90.0, 78.0, -4.0)
        ctx.close_path()
        grad = cairo.LinearGradient(-60.0, -150.0, 70.0, 0.0)
        grad.add_color_stop_rgb(0.0, *hex_to_rgb("#5A3896"))
        grad.add_color_stop_rgb(1.0, *hex_to_rgb("#311B54"))
        ctx.set_source(grad)
        ctx.fill_preserve()
        ctx.set_source_rgb(*hex_to_rgb("#21123A"))
        ctx.set_line_width(5.0)
        ctx.stroke()
        # Faixa dourada + fivela
        ctx.new_path()
        ctx.move_to(-72.0, -24.0)
        ctx.curve_to(-24.0, -14.0, 24.0, -14.0, 72.0, -24.0)
        ctx.line_to(75.0, -8.0)
        ctx.curve_to(24.0, 2.0, -24.0, 2.0, -75.0, -8.0)
        ctx.close_path()
        ctx.set_source_rgb(*hex_to_rgb(COR_CORPO))
        ctx.fill()
        # Estrelinha ciano decorativa na lateral
        ctx.set_source_rgb(*hex_to_rgb(COR_CIANO))
        ctx.arc(-28.0, -68.0, 7.0, 0.0, math.tau)
        ctx.fill()

    elif fantasia == "cientista":
        # Óculos de proteção de laboratório na testa
        ctx.translate(0.0, -376.0)
        ctx.set_source_rgb(*hex_to_rgb("#3A4054"))
        rounded_rect(ctx, -110.0, -22.0, 220.0, 18.0, 8.0)
        ctx.fill()
        for sign in (-1.0, 1.0):
            ctx.set_source_rgb(*hex_to_rgb("#9AA5BE"))
            ctx.arc(sign * 42.0, -14.0, 30.0, 0.0, math.tau)
            ctx.fill()
            ctx.set_source_rgba(*hex_to_rgba("#3FD0E8", 0.55))
            ctx.arc(sign * 42.0, -14.0, 22.0, 0.0, math.tau)
            ctx.fill()
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.7)
            ctx.arc(sign * 42.0 - 7.0, -21.0, 6.0, 0.0, math.tau)
            ctx.fill()

    elif fantasia == "detetive":
        # Quepe deerstalker marrom genérico
        ctx.translate(0.0, -384.0)
        ctx.save()
        ctx.scale(128.0, 22.0)
        ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
        ctx.restore()
        ctx.set_source_rgb(*hex_to_rgb("#6E4F37"))
        ctx.fill()
        ctx.new_path()
        ctx.arc(0.0, -4.0, 82.0, math.pi, math.tau)
        ctx.close_path()
        ctx.set_source_rgb(*hex_to_rgb("#8B6548"))
        ctx.fill_preserve()
        ctx.set_source_rgb(*hex_to_rgb("#4A3321"))
        ctx.set_line_width(4.5)
        ctx.stroke()

    elif fantasia == "pirata":
        # Chapéu pirata escuro com borda dourada
        ctx.translate(0.0, -384.0)
        ctx.new_path()
        ctx.move_to(-135.0, -6.0)
        ctx.curve_to(-100.0, -90.0, -45.0, -92.0, 0.0, -88.0)
        ctx.curve_to(45.0, -92.0, 100.0, -90.0, 135.0, -6.0)
        ctx.curve_to(45.0, 12.0, -45.0, 12.0, -135.0, -6.0)
        ctx.close_path()
        ctx.set_source_rgb(*hex_to_rgb("#262B3A"))
        ctx.fill_preserve()
        ctx.set_source_rgb(*hex_to_rgb(COR_CORPO))
        ctx.set_line_width(6.0)
        ctx.stroke()
        # Emblema de estrela dourada (genérico)
        ctx.set_source_rgb(*hex_to_rgb(COR_CORPO))
        ctx.arc(0.0, -42.0, 12.0, 0.0, math.tau)
        ctx.fill()

    elif fantasia == "astronauta":
        # Capacete bolha translúcido ao redor do corpo
        ctx.set_source_rgba(0.65, 0.90, 1.0, 0.14)
        ctx.arc(0.0, -248.0, 212.0, 0.0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(0.80, 0.95, 1.0, 0.55)
        ctx.set_line_width(6.0)
        ctx.arc(0.0, -248.0, 212.0, 0.0, math.tau)
        ctx.stroke()
        # Reflexo curvo no vidro
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.55)
        ctx.set_line_width(10.0)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.arc(0.0, -248.0, 185.0, math.pi * 1.12, math.pi * 1.38)
        ctx.stroke()

    elif fantasia == "chef":
        # Chapéu toque branco fofo
        ctx.translate(0.0, -384.0)
        ctx.set_source_rgb(0.96, 0.96, 0.98)
        for bx, by, br in ((-56.0, -68.0, 42.0), (0.0, -86.0, 50.0), (56.0, -68.0, 42.0)):
            ctx.arc(bx, by, br, 0.0, math.tau)
            ctx.fill()
        rounded_rect(ctx, -78.0, -48.0, 156.0, 48.0, 10.0)
        ctx.fill()
        ctx.set_source_rgb(*hex_to_rgb("#D6DAE4"))
        ctx.set_line_width(4.0)
        rounded_rect(ctx, -78.0, -48.0, 156.0, 48.0, 10.0)
        ctx.stroke()

    elif fantasia == "explorador":
        # Mochila leve e chapéu de explorador genérico
        ctx.translate(0.0, -360.0)
        ctx.set_source_rgb(*hex_to_rgb("#5A6B45"))
        rounded_rect(ctx, -88.0, -70.0, 176.0, 54.0, 26.0)
        ctx.fill()
        ctx.set_source_rgb(*hex_to_rgb("#8AA265"))
        ctx.set_line_width(5.0)
        ctx.arc(0.0, -58.0, 76.0, math.pi * 1.12, math.pi * 1.88)
        ctx.stroke()
        ctx.translate(0.0, -32.0)
        ctx.set_source_rgb(*hex_to_rgb("#3FD0E8"))
        rounded_rect(ctx, 86.0, 20.0, 76.0, 96.0, 16.0)
        ctx.fill()

    ctx.restore()


def desenhar_pipoca(ctx: cairo.Context, pose: PipocaPose) -> tuple[float, float]:
    """Desenha a mascote Pipoca completa na cena e retorna a posição (hx, hy) da mão direita em coordenadas globais."""
    ctx.save()

    # 1. Sombra no chão (fica fixa no ground_y e encolhe quando Pipoca pula)
    altura_pulo = max(0.0, -pose.offset_y)
    shadow_scale = clamp(1.0 - altura_pulo / 260.0, 0.45, 1.0)
    shadow_alpha = clamp(0.42 - altura_pulo / 420.0, 0.14, 0.42)
    ctx.save()
    ctx.translate(pose.x, pose.ground_y)
    ctx.scale(132.0 * pose.scale * shadow_scale, 20.0 * pose.scale * shadow_scale)
    ctx.set_source_rgba(0.0, 0.0, 0.0, shadow_alpha)
    ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
    ctx.fill()
    ctx.restore()

    # Transformação principal ancorada no ponto de contato no chão
    ctx.translate(pose.x, pose.ground_y + pose.offset_y)
    ctx.scale(pose.scale * pose.scale_x, pose.scale * pose.scale_y)
    ctx.rotate(pose.tilt_rad)

    # 2. Pernas e pés (#5A6074)
    for idx, sign in enumerate((-1.0, 1.0)):
        lx = sign * 58.0
        lift = 0.0
        swing = 0.0
        if pose.walking:
            ph = pose.walk_phase + (0.0 if idx == 0 else math.pi)
            lift = max(0.0, math.sin(ph)) * 22.0
            swing = math.cos(ph) * 14.0

        ctx.save()
        ctx.translate(lx + swing, -lift)
        # Perna vertical
        ctx.set_source_rgb(*hex_to_rgb(COR_PERNAS))
        rounded_rect(ctx, -15.0, -112.0, 30.0, 98.0, 8.0)
        ctx.fill()
        # Sombra sutil no topo da perna sob o corpo
        ctx.set_source_rgba(*hex_to_rgba(COR_PERNAS_SOMBRA, 0.55))
        ctx.rectangle(-15.0, -112.0, 30.0, 16.0)
        ctx.fill()
        # Pé oval
        ctx.save()
        ctx.translate(0.0, -15.0)
        ctx.scale(35.0, 15.5)
        ctx.set_source_rgb(*hex_to_rgb(COR_PERNAS))
        ctx.arc(0.0, 0.0, 1.0, 0.0, math.tau)
        ctx.fill()
        ctx.restore()
        ctx.restore()

    # 3. Braço esquerdo (atrás do corpo)
    _desenhar_braco(ctx, "left", pose.left_arm_mode, pose.arm_phase)

    # 4. Antena (com balanço elástico e LED rosa com glow)
    ctx.save()
    ctx.translate(0.0, -382.0)
    ctx.rotate(pose.antenna_sway)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgb(*hex_to_rgb(COR_BORDA))
    ctx.set_line_width(10.0)
    ctx.move_to(0.0, 4.0)
    ctx.line_to(0.0, -48.0)
    ctx.stroke()
    # Halo suave no LED rosa
    led_grad = cairo.RadialGradient(0.0, -54.0, 4.0, 0.0, -54.0, 36.0)
    led_grad.add_color_stop_rgba(0.0, *hex_to_rgba(COR_ROSA, 0.55))
    led_grad.add_color_stop_rgba(1.0, *hex_to_rgba(COR_ROSA, 0.0))
    ctx.set_source(led_grad)
    ctx.arc(0.0, -54.0, 36.0, 0.0, math.tau)
    ctx.fill()
    # Bolinha LED rosa
    ctx.set_source_rgb(*hex_to_rgb(COR_ROSA))
    ctx.arc(0.0, -54.0, 15.5, 0.0, math.tau)
    ctx.fill()
    # Brilhozinho no LED
    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.65)
    ctx.arc(-4.5, -59.0, 4.5, 0.0, math.tau)
    ctx.fill()
    ctx.restore()

    # 5. Corpo amarelo ("Telinha")
    bx, by, bw, bh = -165.0, -384.0, 330.0, 278.0
    body_grad = cairo.LinearGradient(bx, by, bx, by + bh)
    body_grad.add_color_stop_rgb(0.0, *hex_to_rgb(COR_CORPO_LUZ))
    body_grad.add_color_stop_rgb(0.22, *hex_to_rgb(COR_CORPO))
    body_grad.add_color_stop_rgb(1.0, *hex_to_rgb("#E8B42D"))
    rounded_rect(ctx, bx, by, bw, bh, 44.0)
    ctx.set_source(body_grad)
    ctx.fill_preserve()
    ctx.set_source_rgb(*hex_to_rgb(COR_BORDA))
    ctx.set_line_width(9.0)
    ctx.stroke()

    # 4 rebites/parafusos nos cantos (fiel ao Três caminhos@2x.png)
    ctx.set_source_rgb(*hex_to_rgb(COR_BORDA))
    for rx, ry in (
        (bx + 25.0, by + 25.0),
        (bx + bw - 25.0, by + 25.0),
        (bx + 25.0, by + bh - 25.0),
        (bx + bw - 25.0, by + bh - 25.0),
    ):
        ctx.arc(rx, ry, 6.5, 0.0, math.tau)
        ctx.fill()

    # Fenda horizontal na base do bezel
    rounded_rect(ctx, -38.0, by + bh - 31.0, 76.0, 14.0, 7.0)
    ctx.set_source_rgb(*hex_to_rgb(COR_BORDA))
    ctx.fill()

    # 6. Tela interna (#0B0D12) com leve reflexo superior
    sx, sy, sw, sh = -125.0, -352.0, 250.0, 190.0
    rounded_rect(ctx, sx, sy, sw, sh, 24.0)
    ctx.set_source_rgb(*hex_to_rgb(COR_TELA))
    ctx.fill()
    # Reflexo sutil no topo da tela
    ctx.save()
    rounded_rect(ctx, sx, sy, sw, sh, 24.0)
    ctx.clip()
    sheen = cairo.LinearGradient(0.0, sy, 0.0, sy + sh * 0.55)
    sheen.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.06)
    sheen.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    ctx.set_source(sheen)
    ctx.rectangle(sx, sy, sw, sh * 0.55)
    ctx.fill()
    ctx.restore()

    # 7. Rosto na tela
    desenhar_rosto_pipoca(
        ctx,
        cx=0.0,
        cy=sy + sh / 2.0,
        sw=sw,
        sh=sh,
        expressao=pose.expressao,
        abertura_boca=pose.abertura_boca,
        piscando=pose.piscando,
    )

    # 8. Braço direito (na frente/lateral)
    rhx, rhy = _desenhar_braco(ctx, "right", pose.right_arm_mode, pose.arm_phase)

    # 9. Fantasia / chapéu
    _desenhar_fantasia(ctx, pose.fantasia)

    # Converte posição local da mão direita para coordenadas globais
    cos_r = math.cos(pose.tilt_rad)
    sin_r = math.sin(pose.tilt_rad)
    gx = pose.x + (rhx * cos_r - rhy * sin_r) * pose.scale * pose.scale_x
    gy = pose.ground_y + pose.offset_y + (rhx * sin_r + rhy * cos_r) * pose.scale * pose.scale_y

    ctx.restore()
    return (gx, gy)


def export_expression_rgb565(
    expressao: Expressao,
    width: int = 160,
    height: int = 120,
    big_endian: bool = False,
) -> bytes:
    """Renderiza uma expressão da Pipoca em 160x120 e converte para bitmap RGB565 (ESP32)."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*hex_to_rgb(COR_TELA))
    ctx.paint()
    desenhar_rosto_pipoca(
        ctx,
        cx=width / 2.0,
        cy=height / 2.0,
        sw=width * 0.94,
        sh=height * 0.94,
        expressao=expressao,
        abertura_boca=0.5 if expressao == "explicando" else 0.0,
        piscando=False,
    )
    surface.flush()
    # Cairo ARGB32 em little-endian é BGRA na memória
    buf = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape((height, width, 4))
    b = buf[:, :, 0].astype(np.uint16)
    g = buf[:, :, 1].astype(np.uint16)
    r = buf[:, :, 2].astype(np.uint16)
    rgb565 = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    dtype = ">u2" if big_endian else "<u2"
    return rgb565.astype(dtype).tobytes()


def export_all_expressions_rgb565(
    output_dir: str | Path,
    width: int = 160,
    height: int = 120,
    save_png_preview: bool = True,
) -> dict[Expressao, Path]:
    """Exporta todas as 8 expressões em RGB565 (.bin) e opcionalmente PNG de conferência."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    result: dict[Expressao, Path] = {}
    for expr in EXPRESSOES:
        raw = export_expression_rgb565(expr, width=width, height=height)
        bin_path = out / f"pipoca_{expr}_{width}x{height}.rgb565"
        bin_path.write_bytes(raw)
        result[expr] = bin_path
        if save_png_preview:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
            ctx = cairo.Context(surf)
            ctx.set_source_rgb(*hex_to_rgb(COR_TELA))
            ctx.paint()
            desenhar_rosto_pipoca(
                ctx,
                cx=width / 2.0,
                cy=height / 2.0,
                sw=width * 0.94,
                sh=height * 0.94,
                expressao=expr,
                abertura_boca=0.5 if expr == "explicando" else 0.0,
            )
            surf.write_to_png(str(out / f"pipoca_{expr}_{width}x{height}.png"))
    return result
