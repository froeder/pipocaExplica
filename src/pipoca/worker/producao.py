"""Executores de produção do worker (narração TTS, transcrição/sincronia e render) e paths por projeto."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from pipoca.audio.analise import (
    concatenar_audios_cenas,
    extrair_envelope_amplitude,
    obter_duracao_audio,
    transcrever_ou_fallback,
)
from pipoca.audio.polimento import polir_audio_final
from pipoca.audio.tts import gerar_narracao_cena
from pipoca.config import Settings
from pipoca.db.database import Database
from pipoca.omniroute.client import OmniRouteClient
from pipoca.schema.roteiro import Roteiro


def _imagens_apoio_existentes(data_dir: Path, projeto_id: int, roteiro: Roteiro) -> dict[str, str]:
    """Mapeia cena.id -> PNG de apoio já gerado (se existir)."""
    out: dict[str, str] = {}
    for idx, cena in enumerate(roteiro.cenas):
        p = data_dir / "projetos" / str(projeto_id) / "apoio" / f"cena_{idx:02d}_{cena.id}.png"
        if cena.imagem_apoio and p.is_file():
            out[cena.id] = str(p)
    return out


def _absolutizar_fundos(data_dir: Path, roteiro: Roteiro) -> None:
    """Converte fundo_img relativo ao DATA_DIR em caminho absoluto para o render."""
    from pipoca.omniroute.fundos import resolver_caminho_fundo

    for cena in roteiro.cenas:
        abs_path = resolver_caminho_fundo(data_dir, cena.fundo_img)
        cena.fundo_img = str(abs_path) if abs_path is not None else None

logger = logging.getLogger("pipoca.producao")

FOLGA_AUDIO_S = 0.30
FPS_RENDER = 30


def projeto_dir(data_dir: Path, projeto_id: int) -> Path:
    return data_dir / "projetos" / str(projeto_id)


def audio_cena_path(data_dir: Path, projeto_id: int, cena_idx: int, cena_str_id: str) -> Path:
    return projeto_dir(data_dir, projeto_id) / "audios" / f"cena_{cena_idx:02d}_{cena_str_id}.mp3"


def meta_cena_path(data_dir: Path, projeto_id: int, cena_idx: int, cena_str_id: str) -> Path:
    return projeto_dir(data_dir, projeto_id) / "audios" / f"cena_{cena_idx:02d}_{cena_str_id}.json"


def audio_completo_path(data_dir: Path, projeto_id: int) -> Path:
    return projeto_dir(data_dir, projeto_id) / "audios" / "narracao_completa.m4a"


def video_cena_path(data_dir: Path, projeto_id: int, cena_idx: int, cena_str_id: str) -> Path:
    return projeto_dir(data_dir, projeto_id) / "cenas" / f"cena_{cena_idx:02d}_{cena_str_id}.mp4"


def video_final_path(data_dir: Path, projeto_id: int) -> Path:
    return projeto_dir(data_dir, projeto_id) / "video_final.mp4"


def carregar_meta_cena(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def salvar_meta_cena(path: Path, dados: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _obter_roteiro_para_producao(db: Database, projeto_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
    versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
    if not versao:
        raise RuntimeError(f"Projeto #{projeto_id} não possui roteiro para produção.")
    conteudo = json.loads(versao["conteudo_json"])
    return versao, conteudo


def _resolver_cena_idx(job: dict[str, Any], total_cenas: int) -> int:
    payload = json.loads(job.get("payload_json") or "{}")
    if "cena_idx" in payload and payload["cena_idx"] is not None:
        idx = int(payload["cena_idx"])
    elif job.get("cena_id") is not None:
        idx = int(job["cena_id"]) - 1
    else:
        raise RuntimeError("Job de cena sem índice de cena definido.")
    if idx < 0 or idx >= total_cenas:
        raise RuntimeError(f"Índice de cena {idx} fora do intervalo (0..{total_cenas - 1}).")
    return idx


def _ajustar_duracao_cena(conteudo: dict[str, Any], cena_idx: int, duracao_audio_s: float) -> float:
    """Ajusta a duração da cena ao áudio real respeitando os limites do schema (1..30s e total <=120s)."""
    cenas = conteudo["cenas"]
    outras = sum(float(c["duracao_segundos"]) for i, c in enumerate(cenas) if i != cena_idx)
    max_permitido = max(1.0, min(30.0, 120.0 - outras))
    nova_dur = round(max(1.0, min(max_permitido, duracao_audio_s + FOLGA_AUDIO_S)), 2)
    cenas[cena_idx]["duracao_segundos"] = nova_dur
    return nova_dur


def executar_narracao(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient] = OmniRouteClient,
) -> None:
    projeto_id = int(job["projeto_id"])
    versao, conteudo = _obter_roteiro_para_producao(db, projeto_id)
    cenas = conteudo.get("cenas") or []
    cena_idx = _resolver_cena_idx(job, len(cenas))
    cena = cenas[cena_idx]
    cena_str_id = str(cena["id"])
    payload = json.loads(job.get("payload_json") or "{}")
    forcar = bool(payload.get("forcar", False))

    modelo_tts = runtime_cfg.get("modelo_tts") or settings.modelo_tts
    voz_pipoca = runtime_cfg.get("voz_pipoca") or settings.voz_pipoca

    destino = audio_cena_path(settings.data_dir, projeto_id, cena_idx, cena_str_id)
    client = client_factory(settings, db)
    _, cache_hit = gerar_narracao_cena(
        client=client,
        texto=str(cena["narracao"]),
        modelo=modelo_tts,
        voz=voz_pipoca,
        cache_dir=settings.cache_tts_dir,
        destino_path=destino,
        projeto_id=projeto_id,
        forcar=forcar,
    )

    dur_audio = obter_duracao_audio(destino)
    nova_dur = _ajustar_duracao_cena(conteudo, cena_idx, dur_audio)
    # Limpa palavras_tempo antigas porque o áudio mudou
    cena["palavras_tempo"] = []
    db.atualizar_conteudo_versao_roteiro(int(versao["id"]), conteudo)

    envelope = extrair_envelope_amplitude(destino, fps=FPS_RENDER, duracao_s=nova_dur)
    meta_path = meta_cena_path(settings.data_dir, projeto_id, cena_idx, cena_str_id)
    meta = carregar_meta_cena(meta_path)
    meta.update(
        {
            "cena_idx": cena_idx,
            "cena_id": cena_str_id,
            "modelo_tts": modelo_tts,
            "voz_pipoca": voz_pipoca,
            "cache_hit": cache_hit,
            "duracao_audio_s": round(dur_audio, 3),
            "duracao_cena_s": nova_dur,
            "envelope_boca": envelope,
            "origem_sincronia": None,
            "total_palavras": 0,
        }
    )
    salvar_meta_cena(meta_path, meta)
    logger.info(
        "Narração cena %s (%s) do projeto #%s concluída (%.2fs, cache=%s).",
        cena_idx + 1,
        cena_str_id,
        projeto_id,
        dur_audio,
        cache_hit,
    )


def executar_transcricao(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient] = OmniRouteClient,
) -> None:
    projeto_id = int(job["projeto_id"])
    versao, conteudo = _obter_roteiro_para_producao(db, projeto_id)
    cenas = conteudo.get("cenas") or []
    cena_idx = _resolver_cena_idx(job, len(cenas))
    cena = cenas[cena_idx]
    cena_str_id = str(cena["id"])

    audio_path = audio_cena_path(settings.data_dir, projeto_id, cena_idx, cena_str_id)
    if not audio_path.is_file():
        raise RuntimeError(f"Áudio da cena '{cena_str_id}' não encontrado em {audio_path}.")

    meta_path = meta_cena_path(settings.data_dir, projeto_id, cena_idx, cena_str_id)
    meta = carregar_meta_cena(meta_path)
    dur_audio = float(meta.get("duracao_audio_s") or obter_duracao_audio(audio_path))
    dur_cena = float(cena["duracao_segundos"])
    envelope = meta.get("envelope_boca") or extrair_envelope_amplitude(
        audio_path, fps=FPS_RENDER, duracao_s=dur_cena
    )

    modelo_trans = runtime_cfg.get("modelo_transcricao") or settings.modelo_transcricao
    client = client_factory(settings, db)
    palavras, origem = transcrever_ou_fallback(
        client=client,
        audio_path=audio_path,
        narracao=str(cena["narracao"]),
        modelo=modelo_trans,
        duracao_s=dur_audio,
        envelope=envelope,
        projeto_id=projeto_id,
        fps=FPS_RENDER,
    )

    cena["palavras_tempo"] = [p.model_dump(mode="json") for p in palavras]
    db.atualizar_conteudo_versao_roteiro(int(versao["id"]), conteudo)

    meta.update(
        {
            "duracao_audio_s": round(dur_audio, 3),
            "duracao_cena_s": dur_cena,
            "envelope_boca": envelope,
            "origem_sincronia": origem,
            "total_palavras": len(palavras),
        }
    )
    salvar_meta_cena(meta_path, meta)
    logger.info(
        "Sincronia cena %s (%s) do projeto #%s: %s palavras (%s).",
        cena_idx + 1,
        cena_str_id,
        projeto_id,
        len(palavras),
        origem,
    )


def executar_render(
    db: Database,
    settings: Settings,
    job: dict[str, Any],
    runtime_cfg: dict[str, str],
) -> None:
    from pipoca.render.engine import (
        concatenar_cenas_com_audio,
        renderizar_cena_unica,
        renderizar_roteiro,
    )

    projeto_id = int(job["projeto_id"])
    _, conteudo = _obter_roteiro_para_producao(db, projeto_id)
    roteiro = Roteiro.model_validate(conteudo)
    _absolutizar_fundos(settings.data_dir, roteiro)
    payload = json.loads(job.get("payload_json") or "{}")
    modo = str(payload.get("modo") or "completo")

    audios_por_cena: list[tuple[Path | None, float]] = []
    envelopes_por_cena: dict[str, list[float]] = {}
    tem_algum_audio = False

    for idx, cena in enumerate(roteiro.cenas):
        ap = audio_cena_path(settings.data_dir, projeto_id, idx, cena.id)
        if ap.is_file():
            tem_algum_audio = True
            audios_por_cena.append((ap, cena.duracao_segundos))
        else:
            audios_por_cena.append((None, cena.duracao_segundos))

        meta = carregar_meta_cena(meta_cena_path(settings.data_dir, projeto_id, idx, cena.id))
        if meta.get("envelope_boca"):
            envelopes_por_cena[cena.id] = list(meta["envelope_boca"])

    audio_final: Path | None = None
    if tem_algum_audio:
        audio_final = concatenar_audios_cenas(
            audios_por_cena,
            audio_completo_path(settings.data_dir, projeto_id),
        )
        audio_polido = audio_completo_path(settings.data_dir, projeto_id).with_name("narracao_completa_polida.m4a")
        trilha = str(runtime_cfg.get("trilha_padrao") or settings.trilha_padrao or "procedural")
        audio_final = polir_audio_final(
            narracao_path=audio_final,
            saida_path=audio_polido,
            duracao_s=sum(cena.duracao_segundos for cena in roteiro.cenas),
            roteiro=roteiro,
            assets_dir=settings.assets_dir,
            trilha=trilha,
        )

    cenas_dir = projeto_dir(settings.data_dir, projeto_id) / "cenas"
    cenas_dir.mkdir(parents=True, exist_ok=True)
    saida_video = video_final_path(settings.data_dir, projeto_id)

    if modo == "cena":
        cena_idx = _resolver_cena_idx(job, len(roteiro.cenas))
        cena = roteiro.cenas[cena_idx]
        arquivos_cenas = [
            video_cena_path(settings.data_dir, projeto_id, i, c.id)
            for i, c in enumerate(roteiro.cenas)
        ]
        outros_existem = all(
            p.is_file() for i, p in enumerate(arquivos_cenas) if i != cena_idx
        )
        if outros_existem:
            renderizar_cena_unica(
                roteiro=roteiro,
                cena_idx=cena_idx,
                saida_cena_mp4=arquivos_cenas[cena_idx],
                envelope_boca=envelopes_por_cena.get(cena.id),
                imagem_apoio_path=_imagens_apoio_existentes(settings.data_dir, projeto_id, roteiro).get(cena.id),
            )
            concatenar_cenas_com_audio(arquivos_cenas, saida_video, audio_path=audio_final)
            logger.info(
                "Cena %s (%s) do projeto #%s re-renderizada e concatenada.",
                cena_idx + 1,
                cena.id,
                projeto_id,
            )
            return

    renderizar_roteiro(
        roteiro=roteiro,
        imagens_apoio=_imagens_apoio_existentes(settings.data_dir, projeto_id, roteiro),
        saida_mp4=saida_video,
        paralelo=settings.render_paralelo,
        audio_path=audio_final,
        envelopes_por_cena=envelopes_por_cena,
        cenas_dir=cenas_dir,
    )
    logger.info("Render completo do projeto #%s concluído em %s.", projeto_id, saida_video)
