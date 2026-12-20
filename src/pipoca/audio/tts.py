"""TTS por cena via OmniRoute com cache por hash de texto + modelo + voz."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any

FRASE_TESTE_PADRAO = "Olá! Eu sou a Pipoca e hoje eu vou te explicar uma curiosidade incrível!"


def chave_cache_tts(texto: str, modelo: str, voz: str, formato: str = "mp3") -> str:
    """Calcula hash SHA-256 determinístico para reutilizar áudios idênticos."""
    texto_norm = " ".join((texto or "").strip().split())
    payload = f"{modelo.strip()}|{voz.strip()}|{formato.strip()}|{texto_norm}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _escrever_atomico(destino: Path, dados: bytes) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".tmp")
    tmp.write_bytes(dados)
    os.replace(tmp, destino)


def _copiar_atomico(origem: Path, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".tmp")
    shutil.copyfile(origem, tmp)
    os.replace(tmp, destino)


def gerar_narracao_cena(
    client: Any,
    texto: str,
    modelo: str,
    voz: str,
    cache_dir: Path,
    destino_path: Path,
    projeto_id: int | None = None,
    formato: str = "mp3",
    forcar: bool = False,
) -> tuple[Path, bool]:
    """Gera (ou reaproveita do cache) o áudio de narração de uma cena.

    Retorna `(caminho_destino, cache_hit)`.
    """
    chave = chave_cache_tts(texto, modelo, voz, formato=formato)
    cache_file = cache_dir / f"{chave}.{formato}"

    if not forcar and cache_file.is_file() and cache_file.stat().st_size > 0:
        _copiar_atomico(cache_file, destino_path)
        return destino_path, True

    dados = client.tts(
        texto=texto.strip(),
        modelo=modelo,
        voz=voz,
        projeto_id=projeto_id,
        formato=formato,
    )
    _escrever_atomico(cache_file, dados)
    _copiar_atomico(cache_file, destino_path)
    return destino_path, False


def gerar_teste_voz(
    client: Any,
    modelo: str,
    voz: str,
    texto: str | None = None,
    formato: str = "mp3",
) -> bytes:
    """Gera áudio curto de teste para o botão 'Ouvir a Pipoca' nas Configurações."""
    frase = (texto or "").strip() or FRASE_TESTE_PADRAO
    return client.tts(
        texto=frase,
        modelo=modelo,
        voz=voz,
        projeto_id=None,
        formato=formato,
    )
