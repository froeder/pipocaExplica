"""Testes da Etapa 2 — Schema do roteiro, exportação ESP32 RGB565 e renderizador 1080x1920."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from pipoca.render.engine import renderizar_previews, renderizar_roteiro
from pipoca.render.pipoca_rig import EXPRESSOES, export_expression_rgb565
from pipoca.schema.roteiro import Cena, Roteiro


def test_demo_maldicao_json_eh_valido() -> None:
    roteiro = Roteiro.carregar_json(Path("exemplos/demo_maldicao.json"))
    assert len(roteiro.cenas) >= 4
    assert 30.0 <= roteiro.duracao_total <= 45.0
    cenarios = {c.cenario for c in roteiro.cenas}
    assert len(cenarios) >= 3
    transicoes = {c.transicao_saida for c in roteiro.cenas if c.transicao_saida != "corte"}
    assert len(transicoes) >= 3


def test_roteiro_rejeita_ids_duplicados_e_duracao_excessiva() -> None:
    cena_base = {
        "id": "c1",
        "titulo_topo": "Teste",
        "narracao": "Texto de teste.",
        "duracao_segundos": 5.0,
    }
    with pytest.raises(ValidationError):
        Roteiro(titulo="Dup", tema="Dup", cenas=[Cena(**cena_base), Cena(**cena_base)])

    with pytest.raises(ValidationError):
        Roteiro(
            titulo="Longo",
            tema="Longo",
            cenas=[
                Cena(id=f"c{i}", titulo_topo="T", narracao="N", duracao_segundos=25.0)
                for i in range(6)
            ],
        )


def test_exportacao_esp32_rgb565_todas_expressoes() -> None:
    for exp in EXPRESSOES:
        raw = export_expression_rgb565(exp, width=160, height=120)
        assert len(raw) == 160 * 120 * 2
        # Deve conter pixels distintos (tela preta + olhos/boca ciano + bochechas rosa)
        assert len(set(raw)) > 10


def test_render_video_3s_verificado_com_ffprobe(tmp_path: Path) -> None:
    roteiro = Roteiro(
        titulo="Teste 3 segundos",
        tema="Teste automatizado",
        fantasia_padrao="cientista",
        cenas=[
            Cena(
                id="cena_a",
                titulo_topo="CENA UM",
                subtitulo_topo="Teste rápido",
                narracao="Pipoca testa a primeira cena.",
                duracao_segundos=1.5,
                cenario="noite_magica",
                expressao="feliz",
                transicao_saida="varredura",
                duracao_transicao=0.3,
            ),
            Cena(
                id="cena_b",
                titulo_topo="CENA DOIS",
                subtitulo_topo="Com transição",
                narracao="E agora a segunda cena.",
                duracao_segundos=1.5,
                cenario="campo_energia",
                expressao="surpresa",
                transicao_saida="corte",
            ),
        ],
    )

    previews = renderizar_previews(roteiro, tmp_path / "previews", incluir_zonas_seguras=True)
    assert len(previews) == 3
    assert all(p.is_file() and p.stat().st_size > 1000 for p in previews)

    saida_mp4 = tmp_path / "teste_3s.mp4"
    metricas = renderizar_roteiro(roteiro, saida_mp4, paralelo=2)
    assert saida_mp4.is_file()
    assert metricas.total_quadros == 90
    assert metricas.ms_por_quadro > 0.0

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate",
            "-of",
            "json",
            str(saida_mp4),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(probe.stdout)
    duracao = float(info["format"]["duration"])
    assert 2.7 <= duracao <= 3.3

    video_streams = [s for s in info["streams"] if s["codec_type"] == "video"]
    audio_streams = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert len(video_streams) == 1
    assert len(audio_streams) == 1
    assert video_streams[0]["codec_name"] == "h264"
    assert video_streams[0]["width"] == 1080
    assert video_streams[0]["height"] == 1920
    assert audio_streams[0]["codec_name"] == "aac"


def test_text_extents_aceita_tupla_do_cairocffi():
    from pipoca.render.cairo_compat import text_extents

    class Ctx:
        def text_extents(self, text):
            return (1.0, -8.0, 42.0, 10.0, 44.0, 0.0)

    ext = text_extents(Ctx(), 'oi')
    assert ext.width == 42.0 and ext.height == 10.0


def test_pipoca_oficial_sem_antena_e_cores_planas() -> None:
    import numpy as np

    from pipoca.render.cairo_compat import cairo
    from pipoca.render.pipoca_rig import PipocaPose, desenhar_pipoca

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 600)
    ctx = cairo.Context(surf)
    desenhar_pipoca(ctx, PipocaPose(x=300.0, ground_y=520.0, scale=1.0, fantasia="nenhuma"))
    surf.flush()

    arr = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape((600, 600, 4))
    # Acima do topo do corpo (ground_y - 399 - borda ~ 115): sem antena nem LED rosa
    assert arr[:105, :, 3].max() == 0

    # Moldura superior deve ser amarelo plano #F5C542 (BGRA: 0x42, 0xC5, 0xF5, 0xFF)
    b, g, r, a = arr[135, 300]
    assert (r, g, b, a) == (0xF5, 0xC5, 0x42, 0xFF)

    # Interior da tela deve ser escuro plano #0B0D12
    b, g, r, a = arr[185, 300]
    assert (r, g, b, a) == (0x0B, 0x0D, 0x12, 0xFF)


