"""Polimento final de áudio: trilha, efeitos, ducking da fala e loudnorm."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable

from pipoca.schema.roteiro import Roteiro


def _subprocess_kwargs() -> dict:
    if sys.platform == "win32":
        return {"creationflags": 0x00004000}
    return {}


def _asset_por_tipo(assets_dir: Path, pasta: str, tipo: str) -> Path | None:
    raiz = assets_dir / pasta
    if not raiz.is_dir():
        return None
    for ext in ("*.mp3", "*.wav", "*.m4a", "*.ogg"):
        for caminho in raiz.glob(ext):
            if tipo in caminho.stem.lower():
                return caminho
    return None


def _gerar_sfx_lavfi(tipo: str, duracao: float) -> str:
    if tipo == "whoosh":
        return (
            f"aevalsrc=0.12*sin(2*PI*(260+700*t)*t)*exp(-4*t)"
            f":s=44100:d={duracao:.3f}"
        )
    if tipo == "impacto":
        return (
            f"aevalsrc=0.20*sin(2*PI*55*t)*exp(-6*t)"
            f"+0.08*sin(2*PI*110*t)*exp(-9*t)"
            f":s=44100:d={duracao:.3f}"
        )
    if tipo == "ding":
        return (
            f"aevalsrc=0.10*(sin(2*PI*880*t)+0.55*sin(2*PI*1320*t))*exp(-5*t)"
            f":s=44100:d={duracao:.3f}"
        )
    return (
        f"aevalsrc=0.10*sin(2*PI*440*t)*exp(-12*t)"
        f":s=44100:d={duracao:.3f}"
    )


def polir_audio_final(
    narracao_path: Path,
    saida_path: Path,
    duracao_s: float,
    roteiro: Roteiro,
    assets_dir: Path,
    trilha: str = "procedural",
) -> Path:
    """Mistura fala, trilha procedural/asset, efeitos e normaliza em ~-14 LUFS."""
    narracao = Path(narracao_path)
    saida = Path(saida_path)
    if not narracao.is_file():
        raise RuntimeError(f"Narração final não encontrada: {narracao}")

    saida.parent.mkdir(parents=True, exist_ok=True)
    saida_tmp = saida.with_suffix(".tmp" + saida.suffix)
    duracao = max(0.5, float(duracao_s))

    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(narracao)]

    trilha_asset = None
    if trilha.lower() not in ("", "nenhuma", "procedural"):
        trilha_asset = _asset_por_tipo(assets_dir, "musicas", trilha.lower())
    if trilha_asset is None and trilha.lower() not in ("", "nenhuma"):
        trilha_asset = _asset_por_tipo(assets_dir, "musicas", "")

    if trilha.lower() == "nenhuma":
        cmd += ["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate=44100:d={duracao:.3f}"]
    elif trilha_asset is not None:
        cmd += ["-stream_loop", "-1", "-i", str(trilha_asset)]
    else:
        procedural = (
            f"aevalsrc=0.018*(sin(2*PI*110*t)+0.55*sin(2*PI*165*t)+0.35*sin(2*PI*220*t))"
            f"+0.015*(0.5+0.5*sin(2*PI*2*t))*sin(2*PI*55*t)"
            f":s=44100:d={duracao:.3f}"
        )
        cmd += ["-f", "lavfi", "-i", procedural]

    sfx_tipos = ("whoosh", "impacto", "ding", "pop")
    eventos: list[tuple[str, float]] = []
    tempo = 0.0
    for idx, cena in enumerate(roteiro.cenas):
        if idx == 0:
            eventos.append(("whoosh", tempo))
        elif cena.transicao_saida in ("varredura", "pipoca_puxa"):
            eventos.append(("whoosh", tempo))
        elif cena.transicao_saida in ("flash", "zoom_flash"):
            eventos.append(("impacto", tempo))

        for acao in cena.acoes_pipoca:
            if acao.tipo in ("comemorar", "acenar", "pular"):
                eventos.append(("ding", tempo + min(cena.duracao_segundos, acao.inicio)))
        for obj in cena.objetos:
            if obj.animacao in ("pop", "raio_impacto"):
                eventos.append(("pop" if obj.animacao == "pop" else "impacto", tempo + obj.inicio))
        tempo += cena.duracao_segundos

    sfx_inputs: dict[str, int] = {}
    next_input = 2
    for tipo in sfx_tipos:
        if not any(event_tipo == tipo for event_tipo, _ in eventos):
            continue
        asset = _asset_por_tipo(assets_dir, "sfx", tipo)
        if asset is not None:
            cmd += ["-i", str(asset)]
        else:
            cmd += ["-f", "lavfi", "-i", _gerar_sfx_lavfi("pop" if tipo == "pop" else tipo, 1.0)]
        sfx_inputs[tipo] = next_input
        next_input += 1

    filtros: list[str] = []
    filtros.append(
        f"[0:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        f"apad=whole_dur={duracao:.3f},atrim=0:{duracao:.3f},asetpts=PTS-STARTPTS,asplit=2[narr][narr_sc]"
    )

    if trilha.lower() == "nenhuma":
        filtros.append(
            f"[1:a]volume=0.0001,atrim=0:{duracao:.3f},asetpts=PTS-STARTPTS[music]"
        )
        # Sem trilha não há ducking: descarta a cópia da narração usada como sidechain.
        filtros.append("[narr_sc]anullsink")
    else:
        filtros.append(
            f"[1:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"atrim=0:{duracao:.3f},apad=whole_dur={duracao:.3f},"
            f"volume=0.12,asetpts=PTS-STARTPTS[music_raw]"
        )
        filtros.append(
            "[music_raw][narr_sc]sidechaincompress=threshold=0.018:ratio=8:attack=25:release=300[music]"
        )

    mix_labels = ["[narr]", "[music]"]
    for tipo, inicio in eventos:
        if tipo not in sfx_inputs:
            continue
        entrada = sfx_inputs[tipo]
        delay_ms = max(0, int(inicio * 1000))
        filtros.append(
            f"[{entrada}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume=0.55,atrim=0:1.0,adelay={delay_ms}|{delay_ms},apad=whole_dur={duracao:.3f}[{tipo}]"
        )
        mix_labels.append(f"[{tipo}]")

    filtros.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0,"
        f"loudnorm=I=-14:LRA=7:TP=-1.5,"
        f"atrim=0:{duracao:.3f},asetpts=PTS-STARTPTS[aout]"
    )

    cmd += [
        "-filter_complex",
        ";".join(filtros),
        "-map",
        "[aout]",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        str(saida_tmp),
    ]
    res = subprocess.run(cmd, capture_output=True, **_subprocess_kwargs())
    if res.returncode != 0:
        saida_tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"ffmpeg falhou ao polir o áudio (código {res.returncode}): "
            f"{res.stderr.decode('utf-8', 'ignore')}"
        )
    os.replace(saida_tmp, saida)
    return saida
