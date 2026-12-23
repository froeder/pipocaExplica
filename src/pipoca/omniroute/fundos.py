"""Geração de fundos por imagem (Etapa 8): prompt, cache, pós-processamento e reuso por ambiente_id."""

from __future__ import annotations

import hashlib
import io
import logging
import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from pipoca.config import Settings
from pipoca.omniroute.client import OmniRouteClient, OmniRouteErro, OmniRouteIndisponivel

logger = logging.getLogger("pipoca.fundos")

WIDTH = 1080
HEIGHT = 1920
TAMANHO_PEDIDO = "1024x1792"

SUFIXO_ESTILO = (
    "Ilustração de fundo para vídeo vertical 9:16, estilo flat 2D minimalista "
    "(inspiração Kurzgesagt): POUCAS formas grandes e simples, grandes áreas de cor lisa, "
    "gradientes suaves, quase sem textura e SEM detalhes miúdos (nada de fios, painéis, "
    "telas, engrenagens, letreiros ou objetos pequenos). No máximo 3 ou 4 silhuetas "
    "grandes nas bordas, em tons escuros e dessaturados. Paleta escura e calma "
    "(azul-noite, teal ou roxo) com um único ponto de luz suave. Todo o centro e a metade "
    "inferior ficam praticamente vazios e lisos, como um palco limpo. Sem pessoas, sem "
    "personagens, sem robôs, sem texto, sem letras, sem logos, sem marcas d'água."
)


def montar_prompt_final(prompt_fundo: str) -> str:
    base = (prompt_fundo or "").strip()
    if not base:
        raise ValueError("prompt_fundo vazio")
    return f"{base}. {SUFIXO_ESTILO}"


def resolver_modelo_fundo(runtime_cfg: dict[str, str] | None, settings: Settings) -> str:
    cfg = runtime_cfg or {}
    return (
        (cfg.get("modelo_imagem_fundo") or "").strip()
        or (cfg.get("modelo_imagem") or "").strip()
        or (settings.modelo_imagem_fundo or "").strip()
        or settings.modelo_imagem
    )


def caminho_fundo_projeto(data_dir: Path, projeto_id: int, ambiente_id: str) -> Path:
    return data_dir / "projetos" / str(projeto_id) / "fundos" / f"{ambiente_id}.png"


def caminho_relativo_fundo(projeto_id: int, ambiente_id: str) -> str:
    return f"projetos/{projeto_id}/fundos/{ambiente_id}.png"


def resolver_caminho_fundo(data_dir: Path, fundo_img: str | None) -> Path | None:
    if not fundo_img:
        return None
    p = Path(fundo_img)
    if not p.is_absolute():
        p = data_dir / p
    return p if p.is_file() else None


def _hash_cache(prompt_final: str, modelo: str) -> str:
    return hashlib.sha256(f"{prompt_final}\0{modelo}".encode("utf-8")).hexdigest()


def _pos_processar(img: Image.Image) -> Image.Image:
    out = ImageOps.fit(img.convert("RGB"), (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS)
    out = ImageEnhance.Color(out).enhance(1.12)
    out = ImageEnhance.Contrast(out).enhance(1.08)
    out = ImageEnhance.Brightness(out).enhance(0.9)

    # Vinheta suave (bordas mais escuras)
    vignette = Image.new("L", (WIDTH, HEIGHT), 0)
    draw = ImageDraw.Draw(vignette)
    cx, cy = WIDTH / 2.0, HEIGHT / 2.0
    max_r = ((cx ** 2) + (cy ** 2)) ** 0.5
    for y in range(HEIGHT):
        # Faixas horizontais: mais rápido que pixel a pixel e suficiente para vinheta suave
        dy = (y - cy) / max_r
        # intensidade média da linha (aproximação radial)
        edge = min(1.0, abs(dy) * 1.15 + 0.15)
        alpha = int(55 * edge * edge)
        if alpha > 0:
            draw.line([(0, y), (WIDTH, y)], fill=alpha)
    dark = Image.new("RGB", (WIDTH, HEIGHT), (8, 10, 18))
    out = Image.composite(dark, out, vignette)

    # Faixa escura atrás da legenda (y 1000–1150)
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rectangle((0, 1000, WIDTH, 1150), fill=(8, 10, 18, 110))
    out = Image.alpha_composite(out.convert("RGBA"), overlay).convert("RGB")
    return out


def _salvar_png(img: Image.Image, destino: Path) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp.png")
    img.save(tmp, "PNG", optimize=True)
    os.replace(tmp, destino)
    return destino


def gerar_fundo_cena(
    client: OmniRouteClient,
    settings: Settings,
    *,
    prompt_fundo: str,
    ambiente_id: str,
    projeto_id: int,
    modelo: str,
    forcar: bool = False,
    cache_ambiente: dict[str, str] | None = None,
) -> str:
    """Gera (ou reusa) o fundo da cena e devolve o caminho relativo ao DATA_DIR.

    Reusa por ambiente_id dentro do projeto e por hash(prompt+modelo) em cache_fundos/.
    Propaga OmniRouteIndisponivel; demais falhas sobem como OmniRouteErro/Exception para o caller decidir.
    """
    amb = (ambiente_id or "").strip()
    if not amb:
        raise ValueError("ambiente_id vazio")

    if cache_ambiente is not None and not forcar and amb in cache_ambiente:
        return cache_ambiente[amb]

    rel = caminho_relativo_fundo(projeto_id, amb)
    destino = caminho_fundo_projeto(settings.data_dir, projeto_id, amb)
    if not forcar and destino.is_file() and destino.stat().st_size > 0:
        if cache_ambiente is not None:
            cache_ambiente[amb] = rel
        return rel

    prompt_final = montar_prompt_final(prompt_fundo)
    cache_dir = settings.cache_fundos_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{_hash_cache(prompt_final, modelo)}.png"

    if forcar or not cache_path.is_file() or cache_path.stat().st_size <= 0:
        imagens = client.gerar_imagens(
            prompt=prompt_final,
            modelo=modelo,
            projeto_id=projeto_id,
            quantidade=1,
            tamanho=TAMANHO_PEDIDO,
            tarefa="fundo",
        )
        if not imagens:
            raise OmniRouteErro("Geração de fundo sem imagem retornada.")
        bruto = Image.open(io.BytesIO(imagens[0]))
        processado = _pos_processar(bruto)
        _salvar_png(processado, cache_path)
    else:
        processado = Image.open(cache_path).convert("RGB")

    # Copia (ou regrava) no projeto sob o nome do ambiente_id
    if forcar or not destino.is_file() or destino.resolve() != cache_path.resolve():
        _salvar_png(processado, destino)

    if cache_ambiente is not None:
        cache_ambiente[amb] = rel
    return rel


def gerar_fundo_seguro(
    client: OmniRouteClient,
    settings: Settings,
    cena: dict[str, Any],
    *,
    projeto_id: int,
    modelo: str,
    forcar: bool = False,
    cache_ambiente: dict[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """Tenta gerar o fundo; em falha (exceto offline) devolve (None, aviso)."""
    prompt = (cena.get("prompt_fundo") or "").strip()
    amb = (cena.get("ambiente_id") or "").strip()
    if not prompt or not amb:
        return None, "Fundo: cena sem ambiente_id/prompt_fundo (Diretor ainda não preencheu)."

    try:
        rel = gerar_fundo_cena(
            client,
            settings,
            prompt_fundo=prompt,
            ambiente_id=amb,
            projeto_id=projeto_id,
            modelo=modelo,
            forcar=forcar,
            cache_ambiente=cache_ambiente,
        )
        return rel, None
    except OmniRouteIndisponivel:
        raise
    except Exception as exc:
        logger.warning("Falha ao gerar fundo (%s/%s): %s", projeto_id, amb, exc)
        return None, f"Fundo: falha ao gerar imagem ({exc})."


__all__ = [
    "caminho_fundo_projeto",
    "caminho_relativo_fundo",
    "gerar_fundo_cena",
    "gerar_fundo_seguro",
    "montar_prompt_final",
    "resolver_caminho_fundo",
    "resolver_modelo_fundo",
]
