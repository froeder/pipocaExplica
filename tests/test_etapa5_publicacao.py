from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from pipoca.config import get_settings
from pipoca.db.database import Database
from pipoca.web.app import create_app
from pipoca.worker.publicacao import executar_capa, executar_publicacao


def _settings(tmp_path: Path):
    cfg = get_settings()
    return replace(
        cfg,
        data_dir=tmp_path / "data",
        assets_dir=tmp_path / "assets",
        painel_senha="123",
        modelo_imagem="img-teste",
        modelo_roteiro="chat-teste",
    )


def _roteiro() -> dict:
    return {
        "titulo": "Por que o céu é azul?",
        "tema": "Por que o céu é azul?",
        "gancho": "Olhe para cima",
        "cta": "Siga a Pipoca",
        "tom": "curioso",
        "fantasia_padrao": "nenhuma",
        "cenas": [
            {
                "id": "abertura",
                "titulo_topo": "Por que o céu é azul?",
                "subtitulo_topo": "Ciência",
                "narracao": "O céu parece azul pela dispersão da luz.",
                "duracao_segundos": 3,
                "cenario": "ceu_estrelado",
                "expressao": "explicando",
                "transicao_saida": "corte",
            }
        ],
    }


class FakeOmni:
    def gerar_imagens(self, **kwargs) -> list[bytes]:
        from PIL import Image
        import io

        out = io.BytesIO()
        Image.new("RGB", (512, 512), (30, 40, 90)).save(out, "PNG")
        return [out.getvalue()]

    def chat(self, *args, **kwargs) -> str:
        return json.dumps({
            "titulo": "Por que o céu é azul?",
            "descricao": "Descubra como a luz do Sol pinta o céu.",
            "hashtags": ["#PipocaExplica", "#Ciencia", "#Shorts"],
        }, ensure_ascii=False)


def test_fila_capa_publicacao_e_tela_resultado(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    cfg.ensure_data_dirs()
    app = create_app(cfg)
    db: Database = app.state.db
    projeto = db.criar_projeto("Por que o céu é azul?", enfileirar_roteiro=False)
    db.salvar_versao_roteiro(projeto["id"], _roteiro())
    db.aprovar_versao_roteiro(projeto["id"], 1)
    criados = db.enfileirar_publicacao(projeto["id"])

    assert {job["tipo"] for job in criados} == {"capa", "publicacao"}

    client = TestClient(app)
    login = client.post("/login", data={"senha": "123"}, follow_redirects=False)
    assert login.status_code == 303
    resultado = client.get(f"/projetos/{projeto['id']}/resultado")
    assert resultado.status_code == 200
    assert "Resultado" in resultado.text


def test_executores_capa_metadados_e_capas_verticais(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    projeto = db.criar_projeto("Por que o céu é azul?", enfileirar_roteiro=False)
    db.salvar_versao_roteiro(projeto["id"], _roteiro())
    db.aprovar_versao_roteiro(projeto["id"], 1)
    job_capa = db.enfileirar_capa(projeto["id"])
    job_publicacao = db.enfileirar_job(projeto["id"], "publicacao")
    fake = FakeOmni()

    executar_capa(db, cfg, job_capa, db.obter_configuracoes(cfg), lambda _c, _d: fake)
    executar_publicacao(db, cfg, job_publicacao, db.obter_configuracoes(cfg), lambda _c, _d: fake)

    atualizado = db.obter_projeto(projeto["id"])
    assert atualizado["titulo_publicacao"] == "Por que o céu é azul?"
    assert "#PipocaExplica" in atualizado["hashtags_publicacao"]

    for numero in range(1, 4):
        cp = cfg.data_dir / "projetos" / str(projeto["id"]) / "publicacao" / f"capa_{numero}.png"
        assert cp.is_file()
        with Image.open(cp) as img:
            assert img.size == (1080, 1920)
