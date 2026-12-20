"""Testes de /health, autenticação via PAINEL_SENHA e fluxos básicos do painel."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from pipoca.config import get_settings
from pipoca.web.app import create_app


def _make_client(tmp_path: Path, senha: str = "segredo-pipoca") -> TestClient:
    base = get_settings()
    cfg = replace(
        base,
        data_dir=tmp_path / "data",
        painel_senha=senha,
        session_secret="test-secret-key",
        omniroute_base_url="http://seu-servidor:PORTA/v1",
    )
    app = create_app(cfg)
    return TestClient(app)


def test_health_responde_sem_autenticacao(tmp_path: Path) -> None:
    client = _make_client(tmp_path, senha="segredo-pipoca")
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert body["render_paralelo"] >= 1


def test_painel_exige_login_quando_senha_configurada(tmp_path: Path) -> None:
    client = _make_client(tmp_path, senha="segredo-pipoca")

    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"

    api_resp = client.get("/api/omniroute-status")
    assert api_resp.status_code == 401

    bad_login = client.post("/login", data={"senha": "errada"}, follow_redirects=False)
    assert bad_login.status_code == 401

    ok_login = client.post("/login", data={"senha": "segredo-pipoca"}, follow_redirects=False)
    assert ok_login.status_code == 303
    assert ok_login.headers["location"] == "/"

    home = client.get("/")
    assert home.status_code == 200
    assert "Pipoca Explica" in home.text

    logout = client.post("/logout", follow_redirects=False)
    assert logout.status_code == 303
    after_logout = client.get("/", follow_redirects=False)
    assert after_logout.status_code == 303
    assert after_logout.headers["location"] == "/login"


def test_criar_projeto_e_salvar_configuracoes(tmp_path: Path) -> None:
    client = _make_client(tmp_path, senha="")

    create_resp = client.post(
        "/projetos/novo",
        data={
            "tema": "Por que o céu é azul?",
            "tom": "curioso",
            "duracao_alvo": "45",
            "fantasia": "cientista",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303
    detail_url = create_resp.headers["location"]
    assert detail_url.startswith("/projetos/")

    detail = client.get(detail_url)
    assert detail.status_code == 200
    assert "Por que o céu é azul?" in detail.text
    assert "roteiro" in detail.text

    cfg_resp = client.post(
        "/configuracoes",
        data={
            "modelo_roteiro": "gpt-4o",
            "modelo_tts": "tts-1-hd",
            "voz_pipoca": "alloy",
            "modelo_transcricao": "whisper-1",
            "modelo_imagem": "dall-e-3",
            "trilha_padrao": "procedural",
            "render_janela_inicio": "10:00",
            "render_janela_fim": "22:00",
            "limpeza_dias": "5",
        },
        follow_redirects=True,
    )
    assert cfg_resp.status_code == 200
    assert "Configurações salvas com sucesso." in cfg_resp.text
    assert 'value="gpt-4o"' in cfg_resp.text
    assert 'value="10:00"' in cfg_resp.text


def test_excluir_projeto_apaga_registro_e_arquivos(tmp_path: Path) -> None:
    client = _make_client(tmp_path, senha="")
    resp = client.post(
        "/projetos/novo",
        data={"tema": "Tema a apagar", "tom": "curioso", "duracao_alvo": "45", "fantasia": ""},
        follow_redirects=False,
    )
    url = resp.headers["location"]
    pid = url.rstrip("/").split("/")[-1]
    pasta = tmp_path / "data" / "projetos" / pid
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "video_final.mp4").write_bytes(b"x")

    apagar = client.post(f"/projetos/{pid}/excluir", follow_redirects=False)
    assert apagar.status_code == 303
    assert not pasta.exists()
    assert "Tema a apagar" not in client.get("/").text


def test_todos_objetos_do_catalogo_desenham() -> None:
    from pipoca.render.cairo_compat import cairo
    from pipoca.render.primitivas import OBJETOS_REGISTRY
    from pipoca.schema.roteiro import ObjetoTipo
    from typing import get_args

    assert set(get_args(ObjetoTipo)) == set(OBJETOS_REGISTRY)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 400)
    ctx = cairo.Context(surf)
    for fn in OBJETOS_REGISTRY.values():
        ctx.save()
        ctx.translate(200, 200)
        fn(ctx, 1.3, None)
        ctx.restore()
