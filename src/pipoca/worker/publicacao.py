"""Geração de capas, imagens de apoio e metadados de publicação da Etapa 5."""

from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, get_args

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from pipoca.config import Settings
from pipoca.db.database import Database
from pipoca.omniroute.client import OmniRouteClient, OmniRouteErro, OmniRouteIndisponivel
from pipoca.render.cairo_compat import cairo
from pipoca.render.cenarios import desenhar_cenario, desenhar_vinheta
from pipoca.render.pipoca_rig import PipocaPose, desenhar_pipoca
from pipoca.schema.roteiro import CenarioTipo, Expressao, Fantasia

logger = logging.getLogger("pipoca.publicacao")

WIDTH = 1080
HEIGHT = 1920

_CENARIOS_VALIDOS = set(get_args(CenarioTipo))
_FANTASIAS_VALIDAS = set(get_args(Fantasia))
_VARIACOES_CAPA: tuple[tuple[Expressao, float, float, CenarioTipo], ...] = (
    ("explicando", 520.0, 2.15, "noite_magica"),
    ("feliz", 500.0, 2.25, "ceu_estrelado"),
    ("surpresa", 535.0, 2.20, "biblioteca_magica"),
)


def publicacao_dir(data_dir: Path, projeto_id: int) -> Path:
    return data_dir / "projetos" / str(projeto_id) / "publicacao"


def capa_path(data_dir: Path, projeto_id: int, numero: int) -> Path:
    return publicacao_dir(data_dir, projeto_id) / f"capa_{numero}.png"


def pacote_path(data_dir: Path, projeto_id: int) -> Path:
    return publicacao_dir(data_dir, projeto_id) / "pacote_publicacao.zip"


def imagem_apoio_path(data_dir: Path, projeto_id: int, cena_idx: int, cena_str_id: str) -> Path:
    return data_dir / "projetos" / str(projeto_id) / "apoio" / f"cena_{cena_idx:02d}_{cena_str_id}.png"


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


def _renderizar_fundo_cairo(cenario: CenarioTipo, indice: int) -> Image.Image:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    ctx = cairo.Context(surface)
    desenhar_cenario(ctx, cenario, t=float(indice) * 1.7 + 0.5, cam_pan_x=0.0, w=WIDTH, h=HEIGHT)
    desenhar_vinheta(ctx, cenario, w=WIDTH, h=HEIGHT)
    surface.flush()
    buf = io.BytesIO()
    surface.write_to_png(buf)
    buf.seek(0)
    return Image.open(buf).convert("RGBA")


def _ajustar_fundo(imagem: bytes | None, indice: int, cenario_fallback: CenarioTipo) -> Image.Image:
    fundo: Image.Image | None = None
    if imagem:
        try:
            bruto = Image.open(io.BytesIO(imagem)).convert("RGBA")
            # Cover proporcional para nunca esticar/distorcer a imagem
            fundo = ImageOps.fit(bruto, (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS)
        except Exception:
            fundo = None
    if fundo is None:
        fundo = _renderizar_fundo_cairo(cenario_fallback, indice)
    fundo = fundo.filter(ImageFilter.GaussianBlur(3))
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (8, 10, 18, 95))
    return Image.alpha_composite(fundo, overlay)


def _desenhar_pipoca(
    expressao: Expressao = "explicando",
    fantasia: Fantasia = "nenhuma",
    x: float = 520.0,
    scale: float = 2.15,
) -> Image.Image:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    ctx = cairo.Context(surface)
    pose = PipocaPose(
        x=x,
        ground_y=1680.0,
        scale=scale,
        expressao=expressao,
        fantasia=fantasia,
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
    fantasia: Fantasia = "nenhuma",
    cenario_fallback: CenarioTipo | None = None,
) -> Path:
    expressao, pipoca_x, pipoca_scale, cenario_padrao = _VARIACOES_CAPA[indice % len(_VARIACOES_CAPA)]
    cenario = cenario_fallback if (cenario_fallback in _CENARIOS_VALIDOS and indice == 0) else cenario_padrao
    fundo = _ajustar_fundo(fundo_bytes, indice, cenario)
    fundo.alpha_composite(_desenhar_pipoca(expressao=expressao, fantasia=fantasia, x=pipoca_x, scale=pipoca_scale))

    draw = ImageDraw.Draw(fundo)
    fonte_titulo = _fonte("", 72)
    fonte_sub = _fonte("", 38)
    # Mantém margem direita livre (zona segura de ícones de Shorts/Reels)
    linhas = _wrap_text(draw, titulo, fonte_titulo, 860)
    y = 170
    for linha in linhas:
        caixa = draw.textbbox((0, 0), linha, font=fonte_titulo, stroke_width=2)
        tw = caixa[2] - caixa[0]
        x = max(48, (WIDTH - tw) // 2 - 20)
        draw.text((x + 4, y + 6), linha, font=fonte_titulo, fill=(0, 0, 0, 150), stroke_width=8, stroke_fill=(0, 0, 0, 150))
        draw.text((x, y), linha, font=fonte_titulo, fill=(245, 197, 66, 255), stroke_width=3, stroke_fill=(11, 13, 18, 255))
        y += 86

    if subtitulo:
        sublinhas = _wrap_text(draw, subtitulo, fonte_sub, 740)
        sub_y = y + 28
        for linha in sublinhas[:2]:
            caixa = draw.textbbox((0, 0), linha, font=fonte_sub)
            tw = caixa[2] - caixa[0]
            x = max(64, (WIDTH - tw) // 2 - 20)
            draw.rounded_rectangle((x - 32, sub_y - 18, x + tw + 32, sub_y + 54), radius=28, fill=(11, 13, 18, 210))
            draw.text((x, sub_y), linha, font=fonte_sub, fill=(255, 255, 255, 255))
            sub_y += 82

    saida.parent.mkdir(parents=True, exist_ok=True)
    tmp = saida.with_suffix(".tmp.png")
    fundo.convert("RGB").save(tmp, "PNG", optimize=True)
    os.replace(tmp, saida)
    return saida


def gerar_imagem_apoio_cena(
    client: OmniRouteClient,
    descricao: str,
    modelo: str,
    destino: Path,
    projeto_id: int | None = None,
) -> Path | None:
    """Gera uma ilustração de apoio para o palco da cena via /v1/images/generations."""
    prompt = (
        f"Ilustração educativa limpa representando: {descricao}. "
        "Estilo flat vetorial minimalista: um único objeto central grande, poucas cores, "
        "fundo liso de cor única, sem detalhes miúdos, sem texto, sem logos e sem personagens "
        "protegidos por direitos autorais."
    )
    try:
        imagens = client.gerar_imagens(
            prompt=prompt,
            modelo=modelo,
            projeto_id=projeto_id,
            quantidade=1,
            tamanho="1024x1024",
            tarefa="imagem_apoio",
        )
    except OmniRouteIndisponivel:
        raise
    except (OmniRouteErro, Exception) as exc:
        logger.warning("Imagem de apoio indisponível (%s): %s", destino.name, exc)
        return None

    try:
        img = Image.open(io.BytesIO(imagens[0])).convert("RGBA")
        img = ImageOps.fit(img, (640, 420), method=Image.Resampling.LANCZOS)
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_suffix(".tmp.png")
        img.save(tmp, "PNG", optimize=True)
        os.replace(tmp, destino)
        return destino
    except Exception as exc:
        logger.warning("Falha ao salvar imagem de apoio (%s): %s", destino.name, exc)
        return None


def executar_capa(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient],
) -> None:
    gerar_metadados_publicacao(db, settings, int(job["projeto_id"]), runtime_cfg, client_factory)


def gerar_metadados_publicacao(
    db: Database,
    settings: Settings,
    projeto_id: int,
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient],
) -> None:
    projeto = db.obter_projeto(projeto_id)
    if not projeto:
        raise RuntimeError(f"Projeto #{projeto_id} não encontrado.")
    versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
    if not versao:
        raise RuntimeError(f"Projeto #{projeto_id} não possui roteiro.")
    roteiro = json.loads(versao["conteudo_json"])

    titulo = projeto.get("titulo_publicacao") or roteiro.get("titulo") or projeto["tema"]
    subtitulo = f"{str(roteiro.get('tom') or 'curioso').capitalize()} · Pipoca Explica"
    fantasia_raw = str(roteiro.get("fantasia_padrao") or projeto.get("fantasia") or "nenhuma")
    fantasia: Fantasia = fantasia_raw if fantasia_raw in _FANTASIAS_VALIDAS else "nenhuma"  # type: ignore[assignment]
    cenas = roteiro.get("cenas") or []
    cenario_raw = str(cenas[0].get("cenario")) if cenas and isinstance(cenas[0], dict) else "noite_magica"
    cenario_fallback: CenarioTipo = cenario_raw if cenario_raw in _CENARIOS_VALIDOS else "noite_magica"  # type: ignore[assignment]

    payload = json.loads(job.get("payload_json") or "{}")
    quantidade = max(1, min(int(payload.get("quantidade") or 3), 3))

    imagens: list[bytes] = []
    try:
        modelo = runtime_cfg.get("modelo_imagem") or settings.modelo_imagem
        prompt = (
            f"Fundo vertical ilustrado cinematográfico para um vídeo educativo sobre \"{titulo}\". "
            "Cenário colorido com profundidade, iluminação dramática e contraste forte para celular. "
            "Sem personagens, sem mascotes, sem pessoas, sem texto e sem logos protegidos por direitos autorais."
        )
        imagens = client_factory(settings, db).gerar_imagens(
            prompt=prompt,
            modelo=modelo,
            projeto_id=projeto_id,
            quantidade=quantidade,
            tamanho="1024x1792",
            tarefa="capa",
        )
    except OmniRouteIndisponivel:
        raise
    except Exception as exc:
        logger.warning("Geração remota de fundos de capa falhou no projeto #%s (usando cenário vetorial): %s", projeto_id, exc)

    destino = publicacao_dir(settings.data_dir, projeto_id)
    destino.mkdir(parents=True, exist_ok=True)
    for i in range(quantidade):
        fundo = imagens[i] if i < len(imagens) else (imagens[0] if imagens else None)
        renderizar_capa(
            capa_path(settings.data_dir, projeto_id, i + 1),
            titulo,
            subtitulo,
            fundo,
            i,
            fantasia=fantasia,
            cenario_fallback=cenario_fallback,
        )

    if not projeto.get("capa_escolhida"):
        db.atualizar_publicacao(projeto_id, capa_escolhida=str(capa_path(settings.data_dir, projeto_id, 1)))


def executar_publicacao(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient],
) -> None:
    gerar_metadados_publicacao(db, settings, int(job["projeto_id"]), runtime_cfg, client_factory)


def gerar_metadados_publicacao(
    db: Database,
    settings: Settings,
    projeto_id: int,
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient],
) -> None:
    projeto = db.obter_projeto(projeto_id)
    if not projeto:
        raise RuntimeError(f"Projeto #{projeto_id} não encontrado.")
    versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
    roteiro = json.loads(versao["conteudo_json"]) if versao else {}

    titulo = str(projeto.get("titulo_publicacao") or roteiro.get("titulo") or projeto["tema"]).strip()
    descricao = ""
    hashtags = ""

    prompt = (
        "Crie um título chamativo, descrição curta envolvente e 5 a 8 hashtags para um Short educativo em português. "
        "Responda somente JSON válido com as chaves titulo, descricao, hashtags (lista de strings). "
        f"Tema: {projeto['tema']}. Roteiro: {json.dumps(roteiro, ensure_ascii=False)[:6000]}"
    )
    try:
        modelo = runtime_cfg.get("modelo_roteiro") or settings.modelo_roteiro
        resposta = client_factory(settings, db).chat(
            [
                {"role": "system", "content": "Você cria metadados de publicação para YouTube Shorts/Reels em português brasileiro. Responda apenas JSON válido, sem markdown."},
                {"role": "user", "content": prompt},
            ],
            modelo=modelo,
            tarefa="publicacao",
            projeto_id=projeto_id,
            temperatura=0.7,
        )
        inicio = resposta.find("{")
        fim = resposta.rfind("}")
        meta = json.loads(resposta[inicio:fim + 1]) if inicio >= 0 and fim > inicio else {}
        if meta.get("titulo"):
            titulo = str(meta["titulo"]).strip()[:120]
        descricao = str(meta.get("descricao") or "").strip()[:1000]
        raw_hashtags = meta.get("hashtags") or []
        if isinstance(raw_hashtags, list):
            hashtags = " ".join(
                str(tag).strip() if str(tag).strip().startswith("#") else f"#{str(tag).strip()}"
                for tag in raw_hashtags
                if str(tag).strip()
            )
        else:
            hashtags = str(raw_hashtags).strip()
    except OmniRouteIndisponivel:
        raise
    except Exception as exc:
        logger.warning("Geração de metadados falhou no projeto #%s (usando fallback): %s", projeto_id, exc)

    if not descricao:
        descricao = f"{titulo} — uma explicação rápida e divertida da Pipoca."
    if not hashtags:
        hashtags = "#PipocaExplica #Educacao #Shorts"
    db.atualizar_publicacao(projeto_id, titulo=titulo, descricao=descricao, hashtags=hashtags)
