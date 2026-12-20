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
  * Use de 14 a 35 formas bem compostas, com contorno escuro, tons em camadas (cor base + versão mais escura + brilho), sombra projetada, brilhos especulares e detalhes finos (`<path>`, `<circle>`, `<ellipse>`, `<rect>`, `<polygon>`, `<polyline>`, `<line>`, `<g>`) com camadas de sombra e brilho (`fill="#FFFFFF" fill-opacity="0.28"`).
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


_SYSTEM_PROMPT_CENARIO = """Você é o ilustrador de CENÁRIOS (SVG) do canal "Pipoca Explica".
Desenhe elementos decorativos que enriquecem o fundo de uma cena de vídeo vertical 9:16 (ex.: estante com livros, janela com cortina, árvore, montanhas, nuvens, luminária, planta, mesa de laboratório).

REGRAS DE DESENHO (obrigatórias):
- Cada elemento é um `<svg viewBox="0 0 400 400" xmlns="http://www.w3.org/2000/svg">...</svg>` com FUNDO TRANSPARENTE (nada de retângulo cobrindo a área toda).
- Desenhe o elemento centralizado, ocupando bem a área x=20..380, y=20..380.
- Estilo cartoon vetorial combinando com a mascote Pipoca, com 25 a 60 formas, gradientes, profundidade em camadas (fundo/meio/frente), detalhes (texturas simples, frisos, folhas, tijolos, reflexos) e camadas de sombra (`fill="#000000" fill-opacity="0.18"`) e brilho (`fill="#FFFFFF" fill-opacity="0.22"`).
- Camada "fundo": cores mais escuras/dessaturadas e contorno fino (`stroke-width="2"`) para não brigar com o primeiro plano.
- Camadas "meio" e "frente": contorno `#0B0D12` com `stroke-width="4"`, `stroke-linecap="round"`, `stroke-linejoin="round"`.
- Cores sólidas em hexadecimal (`#RRGGBB`) coerentes com a paleta e a iluminação da cena.
- PROIBIDO: `<text>`, `<style>`, `<defs>`, gradientes, `url(...)`, `<filter>`, `<image>`, `<script>`, logos de marcas ou personagens protegidos por direito autoral.
- Responda APENAS com um JSON válido no formato:
{"elementos": [{"indice": 0, "svg": "<svg viewBox=\\"0 0 400 400\\">...</svg>"}]}"""


def _pedir_svgs(
    client: OmniRouteClient,
    *,
    modelo: str,
    sistema: str,
    usuario: str,
    chave: str,
    total: int,
    projeto_id: int | None,
    cena_id: Any,
) -> dict[int, str]:
    """Faz a chamada ao OmniRoute e devolve {indice: svg_validado}."""
    mensagens = [
        {"role": "system", "content": sistema},
        {"role": "user", "content": usuario},
    ]
    resposta = client.chat(mensagens, modelo, tarefa="ilustracoes", projeto_id=projeto_id)
    try:
        dados = _extrair_json_obj(resposta)
    except (ValueError, json.JSONDecodeError) as exc:
        logger.warning("Resposta inválida ao gerar SVGs (%s) da cena %s: %s", chave, cena_id, exc)
        return {}

    saida: dict[int, str] = {}
    for item in dados.get(chave) or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("indice"))
        except (TypeError, ValueError):
            continue
        if not (0 <= idx < total):
            continue
        try:
            saida[idx] = validar_svg(str(item.get("svg") or ""))
        except ValueError as exc:
            logger.info("SVG descartado cena=%s %s=%s: %s", cena_id, chave, idx, exc)
    return saida


def _contexto_cena(tema: str, cena: dict[str, Any]) -> str:
    return (
        f"Tema do vídeo: {tema}\n"
        f"Cena: {cena.get('titulo_topo', '')} — {cena.get('narracao', '')}\n"
        f"Cenário base: {cena.get('cenario', '')}\n"
        f"Prompt visual da cena: {cena.get('prompt_visual') or '(não informado)'}\n"
        f"Direção de animação da cena: {cena.get('prompt_animacao') or '(não informada)'}\n\n"
    )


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
        _contexto_cena(tema, cena)
        + "Desenhe um SVG vetorial detalhado e expressivo para CADA objeto desta lista:\n"
        + f"{json.dumps(alvos, ensure_ascii=False, indent=2)}\n\n"
        + "Retorne apenas o JSON com a chave `objetos` contendo `indice` e `svg`."
    )
    svgs = _pedir_svgs(
        client,
        modelo=modelo,
        sistema=_SYSTEM_PROMPT,
        usuario=user_prompt,
        chave="objetos",
        total=len(objetos),
        projeto_id=projeto_id,
        cena_id=cena.get("id"),
    )
    for idx, svg in svgs.items():
        objetos[idx]["svg"] = svg
    return len(svgs)


def gerar_svgs_elementos_cenario(
    client: OmniRouteClient,
    *,
    modelo: str,
    tema: str,
    cena: dict[str, Any],
    projeto_id: int | None = None,
    forcar: bool = False,
) -> int:
    """Gera os SVGs dos `elementos_cenario` da cena (in-place). Retorna quantos foram atualizados."""
    elementos = cena.get("elementos_cenario") or []
    alvos = [
        {
            "indice": idx,
            "camada": el.get("camada") or "meio",
            "descricao_visual": el.get("descricao_visual") or "",
        }
        for idx, el in enumerate(elementos)
        if forcar or not (el.get("svg") or "").strip()
    ]
    if not alvos:
        return 0

    user_prompt = (
        _contexto_cena(tema, cena)
        + "Desenhe um SVG de cenário para CADA elemento desta lista (respeite a camada de cada um):\n"
        + f"{json.dumps(alvos, ensure_ascii=False, indent=2)}\n\n"
        + "Retorne apenas o JSON com a chave `elementos` contendo `indice` e `svg`."
    )
    svgs = _pedir_svgs(
        client,
        modelo=modelo,
        sistema=_SYSTEM_PROMPT_CENARIO,
        usuario=user_prompt,
        chave="elementos",
        total=len(elementos),
        projeto_id=projeto_id,
        cena_id=cena.get("id"),
    )
    for idx, svg in svgs.items():
        elementos[idx]["svg"] = svg
    return len(svgs)


__all__ = ["gerar_svgs_cena", "gerar_svgs_elementos_cenario"]
