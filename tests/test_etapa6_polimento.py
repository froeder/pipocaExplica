from __future__ import annotations

import json
import subprocess
from pathlib import Path

from pipoca.audio.polimento import polir_audio_final
from pipoca.render.cairo_compat import cairo
from pipoca.render.primitivas import desenhar_zonas_seguras
from pipoca.schema.roteiro import Cena, Roteiro


def _gerar_narracao(tmp_path: Path, duracao: float = 2.0) -> Path:
    destino = tmp_path / "narracao.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duracao}",
            "-c:a",
            "libmp3lame",
            str(destino),
        ],
        check=True,
        capture_output=True,
    )
    return destino


def test_polimento_adiciona_trilha_sfx_ducking_e_loudnorm(tmp_path: Path) -> None:
    narracao = _gerar_narracao(tmp_path)
    roteiro = Roteiro(
        titulo="Teste de áudio",
        tema="Teste",
        cenas=[
            Cena(
                id="abertura",
                titulo_topo="Gancho",
                narracao="Uma frase curta para testar.",
                duracao_segundos=2.0,
                cenario="espaco_sideral",
                transicao_saida="zoom_flash",
                objetos=[
                    {
                        "tipo": "grafico",
                        "animacao": "pop",
                        "inicio": 0.2,
                    }
                ],
            )
        ],
    )

    assets = tmp_path / "assets"
    (assets / "musicas").mkdir(parents=True)
    (assets / "sfx").mkdir(parents=True)
    saida = tmp_path / "final_polido.m4a"
    polir_audio_final(
        narracao,
        saida,
        duracao_s=2.0,
        roteiro=roteiro,
        assets_dir=assets,
        trilha="procedural",
    )

    assert saida.is_file() and saida.stat().st_size > 1000
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_name,sample_rate,channels",
            "-of",
            "json",
            str(saida),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    info = json.loads(probe.stdout)
    assert float(info["format"]["duration"]) >= 1.8
    assert any(s["codec_name"] == "aac" for s in info["streams"])


def test_zonas_seguras_revisadas_e_novo_cenario_validos(tmp_path: Path) -> None:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1080, 1920)
    ctx = cairo.Context(surface)
    desenhar_zonas_seguras(ctx, 1080, 1920)
    png = tmp_path / "zonas.png"
    surface.write_to_png(str(png))
    assert png.is_file() and png.stat().st_size > 1000

    roteiro = Roteiro(
        titulo="Espaço",
        tema="Espaço",
        fantasia_padrao="explorador",
        cenas=[
            Cena(
                id="espaco",
                titulo_topo="Espaço",
                narracao="Um novo cenário ilustrado.",
                duracao_segundos=3.0,
                cenario="espaco_sideral",
                figurantes=[
                    {
                        "nome": "Exploradora",
                        "papel": "explorador",
                        "x": 0.25,
                        "y": 0.60,
                    }
                ],
            )
        ],
    )
    assert roteiro.cenas[0].cenario == "espaco_sideral"
    assert roteiro.cenas[0].figurantes[0].papel == "explorador"
