"""Testes da Etapa 8 — fundos gerados por imagem."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from pipoca.config import Settings
from pipoca.omniroute.diretor import aplicar_direcao
from pipoca.omniroute.fundos import (
    gerar_fundo_cena,
    gerar_fundo_seguro,
    montar_prompt_final,
)
from pipoca.omniroute.client import OmniRouteErro, OmniRouteIndisponivel
from pipoca.render.cairo_compat import cairo
from pipoca.render.engine import desenhar_quadro_cena
from pipoca.schema.roteiro import Cena
from pipoca.web.app import aplicar_edicoes


def _png_bytes(w: int = 64, h: int = 112, color=(30, 40, 80)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeImgClient:
    def __init__(self, payloads: list[bytes] | None = None, falhar: Exception | None = None) -> None:
        self.payloads = list(payloads or [_png_bytes()])
        self.falhar = falhar
        self.chamadas: list[dict[str, Any]] = []

    def gerar_imagens(self, prompt, modelo, projeto_id=None, quantidade=1, tamanho="1024x1792", tarefa="fundo"):
        self.chamadas.append(
            {
                "prompt": prompt,
                "modelo": modelo,
                "projeto_id": projeto_id,
                "quantidade": quantidade,
                "tamanho": tamanho,
                "tarefa": tarefa,
            }
        )
        if self.falhar is not None:
            raise self.falhar
        if not self.payloads:
            raise OmniRouteErro("sem imagem")
        return [self.payloads.pop(0)]


@pytest.fixture()
def settings_tmp(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        assets_dir=Path(__file__).resolve().parents[1] / "assets",
        painel_senha="p",
        session_secret="x" * 32,
        omniroute_base_url="http://seu-servidor:PORTA/v1",
        omniroute_api_key="test",
        omniroute_timeout=30,
        omniroute_health_timeout=5,
        omniroute_retry_interval=10,
        modelo_roteiro="m",
        modelo_tts="t",
        voz_pipoca="v",
        modelo_transcricao="w",
        modelo_imagem="img",
        render_paralelo_raw="1",
        render_paralelo=1,
        render_janela_inicio="",
        render_janela_fim="",
        limpeza_dias=7,
        trilha_padrao="procedural",
        worker_poll_interval=1,
        modelo_imagem_fundo="",
    )
    s.ensure_data_dirs()
    return s


def test_montar_prompt_final_inclui_estilo() -> None:
    p = montar_prompt_final("Quarto escuro com janela azulada e abajur quente.")
    assert "Quarto escuro" in p
    assert "9:16" in p
    assert "Sem pessoas" in p


def test_aplicar_direcao_preenche_ambiente_e_invalida_fundo() -> None:
    cena = {
        "id": "cena_1",
        "titulo_topo": "T",
        "subtitulo_topo": "S",
        "narracao": "Oi",
        "duracao_segundos": 4.0,
        "cenario": "laboratorio",
        "expressao": "explicando",
        "ambiente_id": "lab_antigo",
        "prompt_fundo": "lab antigo",
        "fundo_img": "projetos/1/fundos/lab_antigo.png",
        "objetos": [],
    }
    direcao = {
        "prompt_animacao": "lab detalhado " + ("x" * 40),
        "cenario": "laboratorio",
        "expressao": "explicando",
        "elementos_cenario": [
            {"descricao_visual": "a", "camada": "fundo", "x": 0.2, "y": 0.3, "escala": 2.0},
            {"descricao_visual": "b", "camada": "meio", "x": 0.8, "y": 0.5},
            {"descricao_visual": "c", "camada": "frente", "x": 0.05, "y": 0.9},
        ],
        "objetos": [
            {"tipo": "planeta", "label": "A", "x": 0.3, "y": 0.5},
            {"tipo": "seta", "label": "B", "x": 0.5, "y": 0.5},
            {"tipo": "engrenagem", "label": "C", "x": 0.7, "y": 0.5},
        ],
        "ambiente_id": "lab_novo",
        "prompt_fundo": "Novo laboratório noturno com bancadas escuras e luz fria no fundo.",
    }
    nova = aplicar_direcao(cena, direcao)
    assert nova["ambiente_id"] == "lab_novo"
    assert "laboratório" in (nova["prompt_fundo"] or "").lower() or "laboratorio" in (nova["prompt_fundo"] or "").lower()
    assert nova["fundo_img"] is None


def test_cache_por_ambiente_id_reusa_uma_geracao(settings_tmp: Settings) -> None:
    client = _FakeImgClient([_png_bytes(), _png_bytes()])
    cache: dict[str, str] = {}
    rel1 = gerar_fundo_cena(
        client,
        settings_tmp,
        prompt_fundo="Sala noturna com janela azul e abajur quente no canto.",
        ambiente_id="quarto_noite",
        projeto_id=7,
        modelo="img",
        cache_ambiente=cache,
    )
    rel2 = gerar_fundo_cena(
        client,
        settings_tmp,
        prompt_fundo="Sala noturna com janela azul e abajur quente no canto.",
        ambiente_id="quarto_noite",
        projeto_id=7,
        modelo="img",
        cache_ambiente=cache,
    )
    assert rel1 == rel2 == "projetos/7/fundos/quarto_noite.png"
    assert len(client.chamadas) == 1
    assert (settings_tmp.data_dir / rel1).is_file()
    assert list(settings_tmp.cache_fundos_dir.glob("*.png"))


def test_fallback_quando_geracao_falha(settings_tmp: Settings) -> None:
    client = _FakeImgClient(falhar=OmniRouteErro("boom"))
    cena = {
        "ambiente_id": "servidor_casa",
        "prompt_fundo": "Corredor de servidores em tons frios com um ponto de luz quente.",
        "fundo_img": "antigo.png",
    }
    rel, aviso = gerar_fundo_seguro(
        client,
        settings_tmp,
        cena,
        projeto_id=3,
        modelo="img",
        forcar=True,
    )
    assert rel is None
    assert aviso and aviso.startswith("Fundo:")


def test_omniroute_offline_propaga(settings_tmp: Settings) -> None:
    client = _FakeImgClient(falhar=OmniRouteIndisponivel("offline"))
    with pytest.raises(OmniRouteIndisponivel):
        gerar_fundo_seguro(
            client,
            settings_tmp,
            {"ambiente_id": "x", "prompt_fundo": "Ambiente escuro e vazio no centro."},
            projeto_id=1,
            modelo="img",
        )


def test_editar_prompt_fundo_invalida_imagem() -> None:
    roteiro = {
        "titulo": "t",
        "gancho": "g",
        "cta": "c",
        "cenas": [
            {
                "id": "cena_1",
                "titulo_topo": "T",
                "subtitulo_topo": "S",
                "narracao": "Oi",
                "duracao_segundos": 4.0,
                "cenario": "laboratorio",
                "expressao": "explicando",
                "prompt_fundo": "antigo",
                "fundo_img": "projetos/1/fundos/a.png",
                "objetos": [],
            }
        ],
    }
    novo = aplicar_edicoes(roteiro, {"cena_0_prompt_fundo": "Novo ambiente noturno com formas grandes."})
    assert novo["cenas"][0]["fundo_img"] is None
    assert "Novo ambiente" in novo["cenas"][0]["prompt_fundo"]


def test_quadro_renderiza_com_fundo_img(tmp_path: Path) -> None:
    png = tmp_path / "fundo.png"
    Image.new("RGB", (1080, 1920), (18, 24, 48)).save(png)
    cena = Cena.model_validate(
        {
            "id": "cena_1",
            "titulo_topo": "FUNDO",
            "subtitulo_topo": "gerado",
            "narracao": "Olha só este fundo calmo.",
            "duracao_segundos": 3.0,
            "cenario": "noite_magica",
            "expressao": "explicando",
            "fundo_img": str(png),
            "elementos_cenario": [
                {
                    "descricao_visual": "nuvem",
                    "camada": "fundo",
                    "x": 0.5,
                    "y": 0.2,
                    "escala": 2.0,
                    "svg": '<svg viewBox="0 0 400 400" xmlns="http://www.w3.org/2000/svg"><circle cx="200" cy="200" r="80" fill="#fff"/></svg>',
                },
                {
                    "descricao_visual": "vaso",
                    "camada": "meio",
                    "x": 0.2,
                    "y": 0.6,
                    "svg": '<svg viewBox="0 0 400 400" xmlns="http://www.w3.org/2000/svg"><rect x="150" y="150" width="100" height="120" fill="#3FA34D"/></svg>',
                },
            ],
            "objetos": [],
        }
    )
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1080, 1920)
    ctx = cairo.Context(surf)
    desenhar_quadro_cena(ctx, cena=cena, fantasia="nenhuma", t=1.2)
    surf.flush()
    assert any(b != 0 for b in bytes(surf.get_data())[:8000])
