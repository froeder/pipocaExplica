"""Análise de áudio, transcrição palavra a palavra, fallback por amplitude e concatenação."""

from __future__ import annotations

import array
import difflib
import logging
import math
import os
import re
import subprocess
import sys
import unicodedata
import wave
from pathlib import Path
from typing import Any

from pipoca.omniroute.client import OmniRouteErro, OmniRouteIndisponivel
from pipoca.schema.roteiro import PalavraTempo

logger = logging.getLogger("pipoca.audio")

_TOKEN_CLEAN_RE = re.compile(r"[^\w]+", re.UNICODE)


def _subprocess_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": 0x00004000}
    return {}


def _normalizar_token(palavra: str) -> str:
    sem_acento = "".join(
        ch for ch in unicodedata.normalize("NFKD", palavra.lower()) if not unicodedata.combining(ch)
    )
    return _TOKEN_CLEAN_RE.sub("", sem_acento)


def obter_duracao_audio(audio_path: Path) -> float:
    """Obtém a duração do áudio em segundos via ffprobe (com fallback para WAV nativo)."""
    caminho = Path(audio_path)
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(caminho),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            **_subprocess_kwargs(),
        )
        if res.returncode == 0 and res.stdout.strip():
            val = float(res.stdout.strip())
            if val > 0:
                return val
    except (OSError, ValueError, subprocess.SubprocessError):
        pass

    if caminho.suffix.lower() == ".wav":
        with wave.open(str(caminho), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0 and frames > 0:
                return frames / float(rate)

    raise RuntimeError(f"Não foi possível determinar a duração do áudio: {caminho}")


def extrair_envelope_amplitude(
    audio_path: Path,
    fps: int = 30,
    duracao_s: float | None = None,
) -> list[float]:
    """Extrai envelope RMS normalizado [0.0..1.0] na taxa `fps` para sincronia da boca e fallback."""
    caminho = Path(audio_path)
    sample_rate = 8000
    raw_pcm = b""

    try:
        res = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(caminho),
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-f",
                "s16le",
                "-",
            ],
            capture_output=True,
            timeout=30,
            **_subprocess_kwargs(),
        )
        if res.returncode == 0:
            raw_pcm = res.stdout
    except (OSError, subprocess.SubprocessError):
        raw_pcm = b""

    if not raw_pcm and caminho.suffix.lower() == ".wav":
        try:
            with wave.open(str(caminho), "rb") as wf:
                if wf.getsampwidth() == 2 and wf.getnchannels() == 1:
                    sample_rate = wf.getframerate()
                    raw_pcm = wf.readframes(wf.getnframes())
        except (OSError, wave.Error):
            raw_pcm = b""

    if not raw_pcm:
        return []

    usable = len(raw_pcm) - (len(raw_pcm) % 2)
    samples = array.array("h")
    samples.frombytes(raw_pcm[:usable])
    if sys.byteorder == "big":
        samples.byteswap()

    total_samples = len(samples)
    if total_samples == 0:
        return []

    dur_real = total_samples / float(sample_rate)
    alvo_dur = duracao_s if (duracao_s is not None and duracao_s > 0) else dur_real
    num_frames = max(1, int(round(alvo_dur * fps)))
    samples_per_frame = max(1, int(round(sample_rate / float(fps))))

    rms_vals: list[float] = []
    for i in range(num_frames):
        start = i * samples_per_frame
        end = min(total_samples, start + samples_per_frame)
        if start >= total_samples or end <= start:
            rms_vals.append(0.0)
            continue
        acc = 0.0
        for s in samples[start:end]:
            acc += s * s
        rms_vals.append(math.sqrt(acc / float(end - start)) / 32768.0)

    positivos = sorted(v for v in rms_vals if v > 1e-5)
    if not positivos:
        return [0.0] * len(rms_vals)

    ref_idx = min(len(positivos) - 1, int(len(positivos) * 0.95))
    ref = max(positivos[ref_idx], 1e-4)

    norm = [min(1.0, v / ref) for v in rms_vals]

    # Suavização leve (3 pontos) + noise gate para fechar a boca nas pausas
    suav: list[float] = []
    n = len(norm)
    for i in range(n):
        prev_v = norm[i - 1] if i > 0 else norm[i]
        next_v = norm[i + 1] if i + 1 < n else norm[i]
        v = 0.25 * prev_v + 0.5 * norm[i] + 0.25 * next_v
        suav.append(0.0 if v < 0.07 else round(min(1.0, v), 4))
    return suav


def alinhar_transcricao_palavras(
    narracao: str,
    transcricao: dict[str, Any],
    duracao_s: float,
) -> list[PalavraTempo]:
    """Mapeia os timestamps palavra a palavra da transcrição para as palavras da narração."""
    raw_words = transcricao.get("words") or []
    valid_trans: list[tuple[str, float, float]] = []
    for item in raw_words:
        if not isinstance(item, dict):
            continue
        w = str(item.get("word") or item.get("text") or "").strip()
        if not w:
            continue
        try:
            ini = max(0.0, float(item.get("start", 0.0)))
            fim = float(item.get("end", ini + 0.05))
        except (TypeError, ValueError):
            continue
        fim = min(max(fim, ini + 0.03), max(duracao_s, ini + 0.03))
        valid_trans.append((w, ini, fim))

    if not valid_trans:
        return []

    orig_tokens = narracao.split()
    if not orig_tokens:
        return [
            PalavraTempo(palavra=w, inicio=round(i, 3), fim=round(f, 3))
            for w, i, f in valid_trans
        ]

    norm_orig = [_normalizar_token(t) for t in orig_tokens]
    norm_trans = [_normalizar_token(w) for w, _, _ in valid_trans]

    matcher = difflib.SequenceMatcher(None, norm_orig, norm_trans, autojunk=False)
    mapped: list[tuple[float, float] | None] = [None] * len(orig_tokens)
    matched_count = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                _, ini, fim = valid_trans[j1 + k]
                mapped[i1 + k] = (ini, fim)
                matched_count += 1
        elif tag == "replace" and (i2 - i1) == (j2 - j1):
            for k in range(i2 - i1):
                _, ini, fim = valid_trans[j1 + k]
                mapped[i1 + k] = (ini, fim)
                matched_count += 1

    # Se menos de 35% das palavras casarem, usa os tempos da transcrição diretamente
    if matched_count < max(1, int(len(orig_tokens) * 0.35)):
        return [
            PalavraTempo(palavra=w, inicio=round(i, 3), fim=round(max(f, i + 0.03), 3))
            for w, i, f in valid_trans
        ]

    # Interpola lacunas não casadas entre vizinhos conhecidos
    n = len(orig_tokens)
    i = 0
    while i < n:
        if mapped[i] is not None:
            i += 1
            continue
        gap_start = i
        while i < n and mapped[i] is None:
            i += 1
        gap_end = i  # exclusivo

        t_prev = mapped[gap_start - 1][1] if gap_start > 0 and mapped[gap_start - 1] else 0.05
        t_next = mapped[gap_end][0] if gap_end < n and mapped[gap_end] else max(t_prev + 0.2, duracao_s - 0.05)
        if t_next <= t_prev:
            t_next = t_prev + 0.08 * (gap_end - gap_start)

        pesos = [max(2, len(orig_tokens[k])) for k in range(gap_start, gap_end)]
        soma_p = float(sum(pesos))
        cursor = t_prev
        for k, peso in zip(range(gap_start, gap_end), pesos):
            dt = (t_next - t_prev) * (peso / soma_p)
            mapped[k] = (cursor, cursor + max(0.03, dt))
            cursor += dt

    resultado: list[PalavraTempo] = []
    ultimo_fim = 0.0
    for palavra, intervalo in zip(orig_tokens, mapped):
        assert intervalo is not None
        ini = max(0.0, min(intervalo[0], duracao_s - 0.03))
        if ini < ultimo_fim - 0.02:
            ini = ultimo_fim
        fim = max(ini + 0.03, min(intervalo[1], duracao_s))
        ultimo_fim = fim
        resultado.append(PalavraTempo(palavra=palavra, inicio=round(ini, 3), fim=round(fim, 3)))
    return resultado


def _detectar_segmentos_voz(
    envelope: list[float],
    fps: int,
    limiar: float = 0.10,
    min_pausa_s: float = 0.14,
) -> list[tuple[float, float]]:
    """Encontra intervalos [inicio_s, fim_s] onde há voz ativa no envelope."""
    if not envelope:
        return []

    brutos: list[tuple[float, float]] = []
    em_voz = False
    ini = 0.0
    for idx, amp in enumerate(envelope):
        t = idx / float(fps)
        if amp >= limiar and not em_voz:
            em_voz = True
            ini = t
        elif amp < limiar and em_voz:
            em_voz = False
            brutos.append((ini, t))
    if em_voz:
        brutos.append((ini, len(envelope) / float(fps)))

    if not brutos:
        return []

    # Mescla pausas muito curtas entre sílabas
    mesclados: list[tuple[float, float]] = [brutos[0]]
    for s_ini, s_fim in brutos[1:]:
        p_ini, p_fim = mesclados[-1]
        if s_ini - p_fim <= min_pausa_s:
            mesclados[-1] = (p_ini, s_fim)
        else:
            mesclados.append((s_ini, s_fim))
    return [(a, b) for a, b in mesclados if (b - a) >= 0.05]


def fallback_palavras_por_amplitude(
    narracao: str,
    envelope: list[float],
    duracao_s: float,
    fps: int = 30,
) -> list[PalavraTempo]:
    """Divide o tempo pelas palavras usando os segmentos ativos de amplitude do áudio."""
    palavras = narracao.split()
    if not palavras:
        return []

    dur = max(0.5, float(duracao_s))
    segmentos = _detectar_segmentos_voz(envelope, fps=fps)
    if not segmentos:
        margem = min(0.12, dur * 0.05)
        segmentos = [(margem, max(margem + 0.2, dur - margem))]

    # Peso por palavra: tamanho + pequena folga para pontuação
    pesos: list[float] = []
    for p in palavras:
        bonus = 1.8 if p.endswith((".", "!", "?", ";")) else (0.9 if p.endswith((",", ":")) else 0.0)
        pesos.append(max(2.0, float(len(p))) + bonus)

    total_peso = sum(pesos)
    tempo_ativo_total = sum(b - a for a, b in segmentos)

    # Mapeia posição acumulada de tempo ativo [0..tempo_ativo_total] para timestamp real
    def _ativo_para_real(pos: float) -> float:
        restante = max(0.0, min(pos, tempo_ativo_total))
        for a, b in segmentos:
            seg_dur = b - a
            if restante <= seg_dur + 1e-9:
                return a + restante
            restante -= seg_dur
        return segmentos[-1][1]

    out: list[PalavraTempo] = []
    cursor_ativo = 0.0
    for palavra, peso in zip(palavras, pesos):
        dt = tempo_ativo_total * (peso / total_peso)
        ini = _ativo_para_real(cursor_ativo)
        fim = _ativo_para_real(cursor_ativo + dt)
        cursor_ativo += dt
        if fim <= ini:
            fim = min(dur, ini + 0.04)
        out.append(PalavraTempo(palavra=palavra, inicio=round(ini, 3), fim=round(fim, 3)))
    return out


def transcrever_ou_fallback(
    client: Any,
    audio_path: Path,
    narracao: str,
    modelo: str,
    duracao_s: float,
    envelope: list[float],
    projeto_id: int | None = None,
    fps: int = 30,
) -> tuple[list[PalavraTempo], str]:
    """Tenta transcrição palavra a palavra via OmniRoute; se falhar ou não vier words, usa amplitude."""
    try:
        transcricao = client.transcrever(
            audio_path=audio_path,
            modelo=modelo,
            projeto_id=projeto_id,
        )
    except OmniRouteIndisponivel:
        raise
    except (OmniRouteErro, Exception) as exc:
        logger.warning(
            "Transcrição falhou (%s); usando fallback por amplitude do áudio.",
            exc,
        )
        return (
            fallback_palavras_por_amplitude(narracao, envelope, duracao_s, fps=fps),
            "amplitude_fallback",
        )

    palavras = alinhar_transcricao_palavras(narracao, transcricao, duracao_s)
    if palavras:
        return palavras, "transcricao"

    logger.info("Transcrição sem timestamps por palavra; usando fallback por amplitude.")
    return (
        fallback_palavras_por_amplitude(narracao, envelope, duracao_s, fps=fps),
        "amplitude_fallback",
    )


def concatenar_audios_cenas(
    audios_por_cena: list[tuple[Path | None, float]],
    saida_audio: Path,
) -> Path:
    """Concatena os áudios por cena preenchendo/ajustando cada um à duração exata da cena."""
    saida_audio.parent.mkdir(parents=True, exist_ok=True)
    saida_tmp = saida_audio.with_suffix(".tmp" + saida_audio.suffix)

    if not audios_por_cena:
        raise ValueError("Lista de áudios por cena está vazia.")

    cmd: list[str] = ["ffmpeg", "-y", "-loglevel", "error"]
    filtros: list[str] = []
    labels: list[str] = []

    for idx, (audio_path, dur_s) in enumerate(audios_por_cena):
        dur = max(0.5, float(dur_s))
        if audio_path is not None and Path(audio_path).is_file():
            cmd += ["-i", str(audio_path)]
            filtros.append(
                f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[a{idx}]"
            )
        else:
            cmd += [
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=channel_layout=stereo:sample_rate=44100:d={dur:.3f}",
            ]
            filtros.append(f"[{idx}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[a{idx}]")
        labels.append(f"[a{idx}]")

    n = len(audios_por_cena)
    filtros.append(f"{''.join(labels)}concat=n={n}:v=0:a=1[aout]")

    cmd += [
        "-filter_complex",
        ";".join(filtros),
        "-map",
        "[aout]",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(saida_tmp),
    ]

    res = subprocess.run(cmd, capture_output=True, **_subprocess_kwargs())
    if res.returncode != 0:
        saida_tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"ffmpeg falhou ao concatenar áudios (código {res.returncode}): "
            f"{res.stderr.decode('utf-8', 'ignore')}"
        )

    os.replace(saida_tmp, saida_audio)
    return saida_audio
