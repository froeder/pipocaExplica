"""Funções de easing, antecipação, overshoot e squash & stretch."""

from __future__ import annotations

import math


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_in_out_cubic(t: float) -> float:
    t = clamp(t)
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def ease_out_cubic(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_cubic(t: float) -> float:
    t = clamp(t)
    return t * t * t


def ease_out_back(t: float, overshoot: float = 1.70158) -> float:
    t = clamp(t)
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + overshoot * ((t - 1.0) ** 2)


def ease_in_out_back(t: float, overshoot: float = 1.70158) -> float:
    t = clamp(t)
    c2 = overshoot * 1.525
    if t < 0.5:
        return (((2.0 * t) ** 2) * ((c2 + 1.0) * 2.0 * t - c2)) / 2.0
    return ((((2.0 * t - 2.0) ** 2) * ((c2 + 1.0) * (t * 2.0 - 2.0) + c2)) + 2.0) / 2.0


def ease_out_elastic(t: float) -> float:
    t = clamp(t)
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    c4 = (2.0 * math.pi) / 3.0
    return (2.0 ** (-10.0 * t)) * math.sin((t * 10.0 - 0.75) * c4) + 1.0


def squash_stretch_factors(amount: float) -> tuple[float, float]:
    """Calcula (scale_x, scale_y) preservando área aproximada.

    amount > 0 => estica na vertical (stretch);
    amount < 0 => achata na vertical (squash).
    """
    sy = max(0.65, min(1.45, 1.0 + amount))
    sx = 1.0 / math.sqrt(sy)
    return (sx, sy)


def jump_arc_with_anticipation(
    t: float,
    height: float = 110.0,
) -> tuple[float, float, float]:
    """Curva completa de salto: antecipação (0..0.18) -> voo (0.18..0.78) -> acomodação (0.78..1.0).

    Retorna (offset_y, scale_x, scale_y). offset_y negativo = para cima.
    """
    t = clamp(t)
    if t < 0.18:
        # Antecipação: agacha antes de pular
        p = math.sin((t / 0.18) * math.pi * 0.5)
        sx, sy = squash_stretch_factors(-0.18 * p)
        return (10.0 * p, sx, sy)
    if t < 0.78:
        # Voo parabólico com stretch na subida/descida
        u = (t - 0.18) / 0.60
        arc = 4.0 * u * (1.0 - u)
        vel_stretch = abs(1.0 - 2.0 * u) * 0.16
        sx, sy = squash_stretch_factors(vel_stretch)
        return (-height * arc, sx, sy)
    # Acomodação: squash elástico no pouso
    u = (t - 0.78) / 0.22
    damp = math.sin(u * math.pi) * (1.0 - 0.35 * u)
    sx, sy = squash_stretch_factors(-0.20 * damp)
    return (8.0 * damp, sx, sy)


def pop_scale(t: float, duration: float = 0.35) -> float:
    """Escala com pop (overshoot suave) para entrada de objetos e palavras."""
    if t <= 0.0:
        return 0.0
    if t >= duration:
        return 1.0
    return max(0.0, ease_out_back(t / duration, overshoot=1.8))
