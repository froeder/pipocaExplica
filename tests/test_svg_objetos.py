"""Testes de objetos SVG dinâmicos: parser Cairo, artista SVG, worker e painel."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pipoca.config import get_settings
from pipoca.db.database import Database
from pipoca.omniroute.health import OmniRouteStatus
from pipoca.render.cairo_compat import cairo
from pipoca.render.primitivas import desenhar_objeto
from pipoca.render.svg_draw import desenhar_svg, validar_svg
from pipoca.schema.roteiro import ObjetoCena
from pipoca.web.app import create_app
from pipoca.worker.runner import process_one_job

SVG_VULCAO = (
    '<svg viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg">'
    '<g transform="translate(0, 4)">'
    '<polygon points="30,175 82,65 118,65 170,175" fill="#6E473B" stroke="#0B0D12" stroke-width="4"/>'
    '<path d="M 82 65 Q 100 95 118 65 L 128 95 C 110 110 90 110 72 95 Z" fill="#FF6B2B" stroke="#0B0D12" stroke-width="4"/>'
    '<circle cx="100" cy="40" r="18" fill="#B8C2D1" stroke="#0B0D12" stroke-width="3"/>'
    '<rect x="92" y="130" width="16" height="24" rx="5" fill="#F5C542"/>'
    '</g></svg>'
)


class _FakeClient:
    def __init__(self, respostas: list[str]) -> None:
        self._respostas = list(respostas)
        self.chamadas: list[dict] = []

    def chat(self, mensagens: list[dict], modelo: str, *, tarefa: str = "ilustracoes", projeto_id: int | None = None) -> str:
        self.chamadas.append({"tarefa": tarefa, "modelo": modelo, "mensagens": mensagens})
        return self._respostas.pop(0)


def _online(_: object) -> OmniRouteStatus:
    return OmniRouteStatus(online=True, latency_ms=10, detail="ok")


def test_validar_svg_aceita_limpo_e_rejeita_perigoso() -> None:
    limpo = validar_svg(f"```svg\n{SVG_VULCAO}\n```")
    assert limpo.startswith("<svg") and limpo.endswith("</svg>")

    with pytest.raises(ValueError):
        validar_svg('<svg viewBox="0 0 200 200"><script>alert(1)</script><circle cx="50" cy="50" r="20"/></svg>')

    with pytest.raises(ValueError):
        validar_svg('<svg viewBox="0 0 200 200"></svg>')


def test_desenhar_svg_e_objeto_com_fallback() -> None:
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 300)
    ctx = cairo.Context(surf)
    ctx.translate(150, 150)
    assert desenhar_svg(ctx, SVG_VULCAO, tamanho=180.0) is True
    surf.flush()
    assert any(b != 0 for b in surf.get_data())

    # Objeto com SVG válido desenha sem erro
    obj_svg = ObjetoCena(tipo="planeta", label="Vulcão", descricao_visual="vulcão", svg=SVG_VULCAO)
    desenhar_objeto(ctx, obj_svg, t=1.0)

    # Objeto com SVG inválido cai no fallback do catálogo sem lançar exceção
    obj_bad = ObjetoCena(tipo="lampada", label="Ideia", svg="<svg>quebrado")
    desenhar_objeto(ctx, obj_bad, t=1.0)


def test_worker_gera_ilustracoes_svg_e_painel_exibe(tmp_path: Path) -> None:
    cfg = replace(
        get_settings(),
        data_dir=tmp_path / "data",
        painel_senha="",
        session_secret="test-secret",
        omniroute_base_url="http://seu-servidor:PORTA/v1",
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    p = db.criar_projeto("Como funciona um vulcão?")
    # Consome/conclui o job inicial de roteiro salvando uma versão válida
    roteiro_dict = {
        "titulo": "Vulcões!",
        "tema": "Como funciona um vulcão?",
        "gancho": "Já viu um vulcão?",
        "cta": "Segue a Pipoca!",
        "tom": "curioso",
        "fantasia_padrao": "cientista",
        "cenas": [
            {
                "id": "cena_1",
                "titulo_topo": "VULCÃO",
                "subtitulo_topo": "Por dentro",
                "narracao": "A lava sobe pela pressão!",
                "duracao_segundos": 5.0,
                "cenario": "laboratorio",
                "expressao": "explicando",
                "objetos": [
                    {
                        "tipo": "planeta",
                        "label": "Vulcão",
                        "descricao_visual": "vulcão em erupção com lava laranja",
                        "x": 0.5,
                        "y": 0.5,
                    }
                ],
            }
        ],
    }
    db.salvar_versao_roteiro(p["id"], roteiro_dict, origem="llm")
    # Marca job de roteiro inicial como concluído para o próximo job ser o de ilustrações
    jobs_init = db.listar_jobs_projeto(p["id"])
    db.concluir_job(jobs_init[0]["id"], 10)

    app = create_app(cfg)
    client = TestClient(app)

    resp = client.post(
        f"/projetos/{p['id']}/cenas/0/ilustracoes/gerar",
        data={"versao": "1"},
        follow_redirects=False,
    )
    assert resp.status_code == 303

    from test_diretor import direcao_boa

    fake_ai = _FakeClient(
        [
            json.dumps(direcao_boa()),
            json.dumps({"objetos": [{"indice": i, "svg": SVG_VULCAO} for i in range(3)]}),
            json.dumps({"elementos": [{"indice": i, "svg": SVG_VULCAO} for i in range(4)]}),
        ]
    )
    status = process_one_job(db, cfg, omniroute_checker=_online, client_factory=lambda *_: fake_ai)
    assert status == "concluido"

    v = db.obter_versao_roteiro(p["id"], 1)
    assert v is not None
    atualizado = json.loads(v["conteudo_json"])
    assert atualizado["cenas"][0]["objetos"][0]["svg"].startswith("<svg")

    html = client.get(f"/projetos/{p['id']}").text
    assert "data:image/svg+xml;utf8," in html
    assert "Dirigir cenas + gerar SVGs" in html
    assert [c["tarefa"] for c in fake_ai.chamadas] == ["direcao", "ilustracoes", "ilustracoes"]
    assert all(e["svg"].startswith("<svg") for e in atualizado["cenas"][0]["elementos_cenario"])
