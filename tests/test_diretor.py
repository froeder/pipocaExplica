"""Testes do Diretor de animação (prompt dedicado por cena) e da renderização dos elementos de cenário."""

from __future__ import annotations

import json
from typing import Any

from pipoca.omniroute.diretor import OBJ_Y_MIN, aplicar_direcao, dirigir_cena
from pipoca.render.cairo_compat import cairo
from pipoca.render.elementos import resolver_gatilhos
from pipoca.render.engine import desenhar_quadro_cena
from pipoca.schema.roteiro import Cena

SVG_ARVORE = (
    '<svg viewBox="0 0 400 400" xmlns="http://www.w3.org/2000/svg">'
    '<rect x="180" y="220" width="40" height="160" fill="#7A4E2D" stroke="#0B0D12" stroke-width="4"/>'
    '<circle cx="200" cy="170" r="120" fill="#3FA34D" stroke="#0B0D12" stroke-width="4"/>'
    '<circle cx="160" cy="130" r="30" fill="#FFFFFF" fill-opacity="0.22"/>'
    "</svg>"
)


def cena_base() -> dict[str, Any]:
    return {
        "id": "cena_1",
        "titulo_topo": "VULCÃO",
        "subtitulo_topo": "Por dentro",
        "narracao": "A lava sobe pela pressão!",
        "duracao_segundos": 5.0,
        "cenario": "laboratorio",
        "expressao": "explicando",
        "objetos": [{"tipo": "planeta", "label": "Vulcão", "x": 0.5, "y": 0.5}],
    }


def direcao_boa() -> dict[str, Any]:
    return {
        "prompt_animacao": "Laboratório à noite com bancadas, tubos de ensaio borbulhando e um vulcão de maquete.",
        "cenario": "laboratorio",
        "expressao": "explicando",
        "elementos_cenario": [
            {"descricao_visual": "estante com frascos", "camada": "fundo", "x": 0.2, "y": 0.3, "escala": 2.5, "opacidade": 0.7},
            {"descricao_visual": "janela com lua", "camada": "fundo", "x": 0.8, "y": 0.2, "escala": 2.0},
            {"descricao_visual": "bancada com tubos", "camada": "meio", "x": 0.85, "y": 0.62, "animacao": "pulso"},
            {"descricao_visual": "planta no vaso", "camada": "frente", "x": 0.4, "y": 0.5, "escala": 1.4},
        ],
        "objetos": [
            # Dois objetos no mesmo lugar e um em cima do título: o diretor precisa arrumar
            {"tipo": "planeta", "label": "Vulcão", "descricao_visual": "vulcão", "palavra_gatilho": "lava", "x": 0.5, "y": 0.0},
            {"tipo": "seta", "label": "Sobe", "descricao_visual": "seta", "palavra_gatilho": "sobe", "x": 0.5, "y": 0.5},
            {"tipo": "engrenagem", "label": "Pressão", "descricao_visual": "manômetro", "palavra_gatilho": "pressão", "x": 0.5, "y": 0.5},
        ],
        "acoes_pipoca": [{"tipo": "apontar_cima", "inicio": 1.0, "duracao": 1.5}],
        "planos": [{"tipo": "zoom_in", "inicio": 0.0, "duracao": 5.0}],
    }


class _FakeClient:
    def __init__(self, respostas: list[str]) -> None:
        self._respostas = list(respostas)
        self.chamadas: list[dict] = []

    def chat(self, mensagens, modelo, *, tarefa="", projeto_id=None) -> str:
        self.chamadas.append({"tarefa": tarefa, "mensagens": list(mensagens)})
        return self._respostas.pop(0)


def test_aplicar_direcao_arruma_layout() -> None:
    nova = aplicar_direcao(cena_base(), direcao_boa())
    assert nova["direcao_ok"] is True
    objs = nova["objetos"]
    assert len(objs) == 3
    assert all(o["y"] >= OBJ_Y_MIN for o in objs), "objeto não pode invadir o título"
    posicoes = {(round(o["x"], 2), round(o["y"], 2)) for o in objs}
    assert len(posicoes) == 3, "objetos sobrepostos devem ser afastados"
    frente = [e for e in nova["elementos_cenario"] if e["camada"] == "frente"]
    assert frente and all(e["y"] >= 0.88 and (e["x"] <= 0.14 or e["x"] >= 0.86) for e in frente)


def test_dirigir_cena_pede_correcao_quando_cena_fica_pobre() -> None:
    pobre = dict(direcao_boa(), objetos=direcao_boa()["objetos"][:1])
    fake = _FakeClient([json.dumps(pobre), json.dumps(direcao_boa())])
    nova = dirigir_cena(fake, modelo="m", tema="Vulcões", tom="curioso", cena=cena_base())
    assert len(fake.chamadas) == 2
    assert "pelo menos 2" in fake.chamadas[1]["mensagens"][-1]["content"]
    assert len(nova["objetos"]) == 3 and not nova.get("avisos_visuais")


def test_dirigir_cena_resposta_invalida_mantem_cena_com_aviso() -> None:
    fake = _FakeClient(["isso não é json"] * 3)
    nova = dirigir_cena(fake, modelo="m", tema="Vulcões", tom="curioso", cena=cena_base())
    assert nova["objetos"][0]["label"] == "Vulcão"
    assert not nova.get("direcao_ok")
    assert nova["avisos_visuais"]


def test_gatilho_sincroniza_objeto_com_a_fala_e_quadro_renderiza() -> None:
    dados = aplicar_direcao(cena_base(), direcao_boa())
    for e in dados["elementos_cenario"]:
        e["svg"] = SVG_ARVORE
    dados["palavras_tempo"] = [
        {"palavra": "A", "inicio": 0.0, "fim": 0.2},
        {"palavra": "lava", "inicio": 0.3, "fim": 0.7},
        {"palavra": "sobe", "inicio": 0.8, "fim": 1.2},
        {"palavra": "pela", "inicio": 1.3, "fim": 1.5},
        {"palavra": "pressão!", "inicio": 1.6, "fim": 2.4},
    ]
    cena = resolver_gatilhos(Cena.model_validate(dados))
    inicios = [round(o.inicio, 2) for o in cena.objetos]
    assert inicios == [0.15, 0.65, 1.45]

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1080, 1920)
    ctx = cairo.Context(surf)
    desenhar_quadro_cena(ctx, cena=cena, fantasia="nenhuma", t=2.5)
    surf.flush()
    assert any(b != 0 for b in bytes(surf.get_data())[:4000])
