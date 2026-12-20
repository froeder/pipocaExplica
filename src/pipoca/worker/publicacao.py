"""Geração de capas e metadados de publicação da Etapa 5."""

from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pipoca.config import Settings
from pipoca.db.database import Database
from pipoca.omniroute.client import OmniRouteClient
from pipoca.render.cairo_compat import cairo
from pipoca.render.pipoca_rig import PipocaPose, desenhar_pipoca

logger = logging.getLogger("pipoca.publicacao")

WIDTH = 1080
HEIGHT = 1920


def publicacao_dir(data_dir: Path, projeto_id: int) -> Path:
    return data_dir / "projetos" / str(projeto_id) / "publicacao"


def capa_path(data_dir: Path, projeto_id: int, numero: int) -> Path:
    return publicacao_dir(data_dir, projeto_id) / f"capa_{numero}.png"


def pacote_path(data_dir: Path, projeto_id: int) -> Path:
    return publicacao_dir(data_dir, projeto_id) / "pacote_publicacao.zip"


def _fonte(nome: str, tamanho: int) -> ImageFont.FreeTypeFont:
    candidatos = [
        Path(nome),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
    ]
    for caminho in candidatos:
        if caminho.is_file():
            return ImageFont.truetype(str(caminho), tamanho)
    return ImageFont.load_default()


def _ajustar_fundo(imagem: bytes | None, paleta: int) -> Image.Image:
    try:
        fundo = Image.open(io.BytesIO(imagem)).convert("RGBA")
        fundo = fundo.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    except Exception:
        fundo = Image.new("RGBA", (WIDTH, HEIGHT), (
            (12, 18, 42, 255),
            (26, 24, 58, 255),
            (18, 46, 54, 255),
        )[paleta % 3])
        pix = fundo.load()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                r, g, b, a = pix[x, y]
                pix[x, y] = (
                    min(255, r + int(36 * (1 - y / HEIGHT))),
                    min(255, g + int(18 * (y / HEIGHT))),
                    min(255, b + int(50 * (x / WIDTH))),
                    a,
                )
    fundo = fundo.filter(ImageFilter.GaussianBlur(4))
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (8, 10, 18, 110))
    return Image.alpha_composite(fundo, overlay)


def _desenhar_pipoca() -> Image.Image:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    ctx = cairo.Context(surface)
    pose = PipocaPose(
        x=540,
        ground_y=1580,
        scale=2.15,
        expressao="explicando",
        fantasia="nenhuma",
    )
    desenhar_pipoca(ctx, pose)
    surface.flush()
    buffer = io.BytesIO()
    surface.write_to_png(buffer)
    buffer.seek(0)
    return Image.open(buffer).convert("RGBA")


def _wrap_text(draw: ImageDraw.ImageDraw, texto: str, fonte: ImageFont.FreeTypeFont, largura: int) -> list[str]:
    palavras = texto.split()
    linhas: list[str] = []
    atual = ""
    for palavra in palavras:
        teste = f"{atual} {palavra}".strip()
        caixa = draw.textbbox((0, 0), teste, font=fonte)
        if caixa[2] - caixa[0] <= largura:
            atual = teste
        else:
            if atual:
                linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas[:4]


def renderizar_capa(
    saida: Path,
    titulo: str,
    subtitulo: str,
    fundo_bytes: bytes | None,
    indice: int,
) -> Path:
    fundo = _ajustar_fundo(fundo_bytes, indice) if fundo_bytes else _ajustar_fundo(b"", indice)
    fundo.alpha_composite(_desenhar_pipoca())

    draw = ImageDraw.Draw(fundo)
    fonte_titulo = _fonte("", 72)
    fonte_sub = _fonte("", 38)
    linhas = _wrap_text(draw, titulo, fonte_titulo, 900)
    y = 170
    for linha in linhas:
        caixa = draw.textbbox((0, 0), linha, font=fonte_titulo, stroke_width=2)
        tw = caixa[2] - caixa[0]
        x = (WIDTH - tw) // 2
        draw.text((x + 4, y + 6), linha, font=fonte_titulo, fill=(0, 0, 0, 150), stroke_width=8, stroke_fill=(0, 0, 0, 150))
        draw.text((x, y), linha, font=fonte_titulo, fill=(245, 197, 66, 255), stroke_width=3, stroke_fill=(11, 13, 18, 255))
        y += 86

    if subtitulo:
        sublinhas = _wrap_text(draw, subtitulo, fonte_sub, 760)
        sub_y = y + 28
        for linha in sublinhas[:2]:
            caixa = draw.textbbox((0, 0), linha, font=fonte_sub)
            tw = caixa[2] - caixa[0]
            x = (WIDTH - tw) // 2
            draw.rounded_rectangle((x - 32, sub_y - 18, x + tw + 32, sub_y + 54), radius=28, fill=(11, 13, 18, 210))
            draw.text((x, sub_y), linha, font=fonte_sub, fill=(255, 255, 255, 255))
            sub_y += 82

    saida.parent.mkdir(parents=True, exist_ok=True)
    fundo.convert("RGB").save(saida, "PNG", optimize=True)
    return saida


def executar_capa(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient],
) -> None:
    projeto_id = int(job["projeto_id"])
    projeto = db.obter_projeto(projeto_id)
    if not projeto:
        raise RuntimeError(f"Projeto #{projeto_id} não encontrado.")
    versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
    if not versao:
        raise RuntimeError(f"Projeto #{projeto_id} não possui roteiro.")
    roteiro = json.loads(versao["conteudo_json"])

    titulo = projeto.get("titulo_publicacao") or roteiro.get("titulo") or projeto["tema"]
    subtitulo = f"{roteiro.get('tom', 'curioso').capitalize()} · Pipoca Explica"
    payload = json.loads(job.get("payload_json") or "{}")
    quantidade = max(1, min(int(payload.get("quantidade") or 3), 3))

    imagens: list[bytes] = []
    try:
        modelo = runtime_cfg.get("modelo_imagem") or settings.modelo_imagem
        prompt = (
            f"Capa vertical ilustrada para um vídeo educativo brasileiro chamado \"{titulo}\". "
            "Use uma Pipoca mascote amarela original e amigável, cenário mágico genérico, "
            "contraste forte para celular, sem personagens protegidos por direitos, sem texto na imagem."
        )
        imagens = client_factory(settings, db).gerar_imagens(
            prompt=prompt,
            modelo=modelo,
            projeto_id=projeto_id,
            quantidade=quantidade,
            tamanho="1024x1792",
        )
    except Exception as exc:
        logger.warning("Geração remota de capas indisponível no projeto #%s: %s", projeto_id, exc)

    destino = publicacao_dir(settings.data_dir, projeto_id)
    destino.mkdir(parents=True, exist_ok=True)
    for i in range(quantidade):
        fundo = imagens[i] if i < len(imagens) else (imagens[0] if imagens else None)
        renderizar_capa(capa_path(settings.data_dir, projeto_id, i + 1), titulo, subtitulo, fundo, i)

    if not projeto.get("capa_escolhida"):
        db.atualizar_publicacao(projeto_id, capa_escolhida=str(capa_path(settings.data_dir, projeto_id, 1)))


def executar_publicacao(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient],
) -> None:
    projeto_id = int(job["projeto_id"])
    projeto = db.obter_projeto(projeto_id)
    if not projeto:
        raise RuntimeError(f"Projeto #{projeto_id} não encontrado.")
    versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
    roteiro = json.loads(versao["conteudo_json"]) if versao else {}

    titulo = str(projeto.get("titulo_publicacao") or roteiro.get("titulo") or projeto["tema"]).strip()
    descricao = str(projeto.get("descricao_publicacao") or "").strip()
    hashtags = str(projeto.get("hashtags_publicacao") or "").strip()

    if not descricao or not hashtags:
        prompt = (
            "Crie um título, descrição curta e hashtags para um Short educativo em português. "
            "Responda somente JSON válido com as chaves titulo, descricao, hashtags. "
            f"Tema: {projeto['tema']}. Roteiro: {json.dumps(roteiro, ensure_ascii=False)[:6000]}"
        )
        try:
            modelo = runtime_cfg.get("modelo_roteiro") or settings.modelo_roteiro
            resposta = client_factory(settings, db).chat(
                [{"role": "system", "content": "Você cria metadados de vídeo em português brasileiro. Não use markdown."},
                 {"role": "user", "content": prompt}],
                modelo=modelo,
                tarefa="publicacao",
                projeto_id=projeto_id,
                temperatura=0.7,
            )
            inicio = resposta.find("{")
            fim = resposta.rfind("}")
            meta = json.loads(resposta[inicio:fim + 1]) if inicio >= 0 and fim > inicio else {}
            titulo = str(meta.get("titulo") or titulo).strip()[:120]
            descricao = str(meta.get("descricao") or "").strip()[:1000]
            raw_hashtags = meta.get("hashtags") or []
            if isinstance(raw_hashtags, list):
                hashtags = " ".join(
                    tag if str(tag).startswith("#") else f"#{tag}"
                    for tag in raw_hashtags
                )
            else:
                hashtags = str(raw_hashtags).strip()
        except Exception as exc:
            logger.warning("Geração de metadados indisponível no projeto #%s: %s", projeto_id, exc)

    if not descricao:
        descricao = f"{titulo} — uma explicação rápida e divertida da Pipoca."
    if not hashtags:
        hashtags = "#PipocaExplica #Educacao #Shorts"
    db.atualizar_publicacao(projeto_id, titulo=titulo, descricao=descricao, hashtags=hashtags)
