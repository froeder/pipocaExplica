"""Gerador dedicado de ilustrações SVG vetoriais por cena via OmniRoute."""

from __future__ import annotations

import json
import logging
from typing import Any

from pipoca.omniroute.client import OmniRouteClient
from pipoca.render.svg_draw import validar_svg

logger = logging.getLogger("pipoca.svg_artist")

_SYSTEM_PROMPT = """Você é um ilustrador vetorial (SVG) do canal "Pipoca Explica".
Sua tarefa é desenhar objetos ilustrados em SVG limpo para uma cena de vídeo animado vertical.

REGRAS DE DESENHO (obrigatórias):
- Cada objeto deve ser um `<svg viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg">...</svg>` com FUNDO TRANSPARENTE (NÃO coloque retângulo de fundo cobrindo a área toda).
- Desenhe o objeto centralizado ocupando bem a área útil de x=20..180 e y=20..180.
- Estilo cartoon/vetorial vibrante que combine com a mascote Pipoca:
  * Contorno escuro `#0B0D12` (`stroke="#0B0D12" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"`).
  * Use de 6 a 18 formas bem compostas (`<path>`, `<circle>`, `<ellipse>`, `<rect>`, `<polygon>`, `<polyline>`, `<line>`, `<g>`) com camadas de sombra e brilho (`fill="#FFFFFF" fill-opacity="0.28"`).
  * Cores sólidas em hexadecimal (`#RRGGBB`), respeitando a cor principal sugerida quando houver.
- PROIBIDO: `<text>`, `<style>`, `<defs>`, `<linearGradient>`, `<radialGradient>`, `url(...)`, `<filter>`, `<image>`, `<script>`, logos de marcas ou personagens protegidos por direito autoral.
- Responda APENAS com um JSON válido no formato:
{"objetos": [{"indice": 0, "svg": "<svg viewBox=\\"0 0 200 200\\">...</svg>"}]}"""


def _extrair_json_obj(texto: str) -> dict[str, Any]:
    s = (texto or "").strip()
    if s.startswith("```"):
        linhas = [ln for ln in s.splitlines() if not ln.strip().startswith("```")]
        s = "\n".join(linhas).strip()
    inicio, fim = s.find("{"), s.rfind("}")
    if inicio >= 0 and fim > inicio:
        s = s[inicio : fim + 1]
    data = json.loads(s)
    if not isinstance(data, dict):
        raise ValueError("Resposta SVG não é um objeto JSON.")
    return data


def gerar_svgs_cena(
    client: OmniRouteClient,
    *,
    modelo: str,
    tema: str,
    cena: dict[str, Any],
    projeto_id: int | None = None,
    forcar: bool = False,
) -> int:
    """Gera e injeta SVGs validados nos objetos de `cena` (in-place). Retorna quantos foram atualizados."""
    objetos = cena.get("objetos") or []
    alvos: list[dict[str, Any]] = []
    for idx, obj in enumerate(objetos):
        if not forcar and (obj.get("svg") or "").strip():
            continue
        alvos.append(
            {
                "indice": idx,
                "label": obj.get("label") or obj.get("tipo") or f"objeto_{idx}",
                "tipo_fallback": obj.get("tipo") or "",
                "descricao_visual": obj.get("descricao_visual") or obj.get("label") or obj.get("tipo") or "",
                "cor_sugerida": obj.get("cor"),
            }
        )

    if not alvos:
        return 0

    user_prompt = (
        f"Tema do vídeo: {tema}\n"
        f"Cena: {cena.get('titulo_topo', '')} — {cena.get('narracao', '')}\n"
        f"Prompt visual da cena: {cena.get('prompt_visual') or '(não informado)'}\n\n"
        f"Desenhe um SVG vetorial detalhado e expressivo para CADA objeto desta lista:\n"
        f"{json.dumps(alvos, ensure_ascii=False, indent=2)}\n\n"
        "Retorne apenas o JSON com a chave `objetos` contendo `indice` e `svg`."
    )

    mensagens = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    resposta = client.chat(mensagens, modelo, tarefa="ilustracoes", projeto_id=projeto_id)
    try:
        dados = _extrair_json_obj(resposta)
    except (ValueError, json.JSONDecodeError) as exc:
        logger.warning("Resposta inválida ao gerar SVGs da cena %s: %s", cena.get("id"), exc)
        return 0

    itens = dados.get("objetos") or []
    atualizados = 0
    for item in itens:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("indice"))
        except (TypeError, ValueError):
            continue
        if not (0 <= idx < len(objetos)):
            continue
        svg_raw = str(item.get("svg") or "")
        try:
            svg_limpo = validar_svg(svg_raw)
        except ValueError as exc:
            logger.info("SVG descartado (fallback catálogo) cena=%s obj=%s: %s", cena.get("id"), idx, exc)
            continue
        objetos[idx]["svg"] = svg_limpo
        atualizados += 1

    return atualizados


__all__ = ["gerar_svgs_cena"]
