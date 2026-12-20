"""Etapa 3: roteirista via OmniRoute, worker e fluxo de aprovação."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pipoca.config import get_settings
from pipoca.db.database import Database
from pipoca.omniroute.client import OmniRouteIndisponivel
from pipoca.omniroute.health import OmniRouteStatus
from pipoca.omniroute.scriptwriter import RoteiroInvalido, gerar_roteiro
from pipoca.web.app import create_app
from pipoca.worker.runner import process_one_job

EXEMPLO = Path(__file__).resolve().parents[1] / "exemplos" / "demo_maldicao.json"


def _roteiro_json() -> str:
    return EXEMPLO.read_text(encoding="utf-8")


class ClienteFalso:
    def __init__(self, respostas: list):
        self.respostas = list(respostas)
        self.chamadas: list[list[dict]] = []

    def chat(self, mensagens, modelo, tarefa="roteiro", projeto_id=None, temperatura=0.7):
        self.chamadas.append(mensagens)
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _settings(tmp_path: Path, **extra):
    return replace(
        get_settings(),
        data_dir=tmp_path / "data",
        painel_senha="",
        omniroute_base_url="http://seu-servidor:PORTA/v1",
        **extra,
    )


ONLINE = lambda s: OmniRouteStatus(online=True, detail="ok", latency_ms=1)  # noqa: E731


def _gerar(cliente, **kw):
    return gerar_roteiro(cliente, modelo="m", tema="t", tom="misterioso", duracao_alvo=45, fantasia=None, **kw)


def test_gerar_roteiro_valido_com_cercas_markdown() -> None:
    cli = ClienteFalso(["```json\n" + _roteiro_json() + "\n```"])
    assert _gerar(cli).cenas


def test_correcao_automatica_apos_resposta_invalida() -> None:
    cli = ClienteFalso(["{nao eh json", _roteiro_json()])
    assert _gerar(cli).cenas
    assert len(cli.chamadas) == 2


def test_falha_apos_esgotar_correcoes() -> None:
    cli = ClienteFalso(["lixo"] * 5)
    with pytest.raises(RoteiroInvalido):
        _gerar(cli)


def test_worker_gera_versao_e_aprova(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    db = Database(s.db_path)
    p = db.criar_projeto("Tema", tom="misterioso")
    cli = ClienteFalso([_roteiro_json()])
    res = process_one_job(db, s, omniroute_checker=ONLINE, client_factory=lambda *_: cli)
    assert res == "concluido"
    assert db.obter_projeto(p["id"])["status"] == "aguardando_aprovacao"
    v = db.obter_versao_roteiro(p["id"])
    assert v["versao"] == 1
    assert db.aprovar_versao_roteiro(p["id"], 1)
    assert db.obter_projeto(p["id"])["status"] == "aprovado"


def test_rejeicao_gera_nova_versao_com_comentario(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    db = Database(s.db_path)
    p = db.criar_projeto("Tema")
    process_one_job(db, s, omniroute_checker=ONLINE, client_factory=lambda *_: ClienteFalso([_roteiro_json()]))
    db.registrar_rejeicao(p["id"], 1, "mais engraçado")
    cli = ClienteFalso([_roteiro_json()])
    process_one_job(db, s, omniroute_checker=ONLINE, client_factory=lambda *_: cli)
    assert "mais engraçado" in json.dumps(cli.chamadas[0], ensure_ascii=False)
    assert db.obter_versao_roteiro(p["id"])["versao"] == 2
    assert db.obter_versao_roteiro(p["id"], 1)["comentario_revisao"] == "mais engraçado"


def test_omniroute_cai_durante_job_vai_para_espera(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    db = Database(s.db_path)
    db.criar_projeto("Tema")
    cli = ClienteFalso([OmniRouteIndisponivel("fora")])
    res = process_one_job(db, s, omniroute_checker=ONLINE, client_factory=lambda *_: cli)
    assert res == "aguardando_omniroute"


def test_roteiro_invalido_marca_erro(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    db = Database(s.db_path)
    p = db.criar_projeto("Tema")
    cli = ClienteFalso(["lixo"] * 5)
    res = process_one_job(db, s, omniroute_checker=ONLINE, client_factory=lambda *_: cli)
    assert res == "erro"
    assert db.obter_projeto(p["id"])["status"] == "erro"


def test_painel_edita_aprova_e_rejeita(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    db = Database(s.db_path)
    p = db.criar_projeto("Tema", enfileirar_roteiro=False)
    db.salvar_versao_roteiro(p["id"], json.loads(_roteiro_json()))
    client = TestClient(create_app(s))
    url = f"/projetos/{p['id']}"

    page = client.get(url)
    assert page.status_code == 200 and "Aprovar roteiro" in page.text

    r = client.post(
        f"{url}/roteiro/salvar",
        data={"titulo": "Novo título", "cena_0_presente": "1", "cena_0_narracao": "Nova fala", "cena_0_duracao_segundos": "5"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    v2 = db.obter_versao_roteiro(p["id"])
    assert v2["versao"] == 2 and v2["origem"] == "manual"
    assert json.loads(v2["conteudo_json"])["cenas"][0]["narracao"] == "Nova fala"

    bad = client.post(
        f"{url}/roteiro/salvar",
        data={"cena_0_presente": "1", "cena_0_duracao_segundos": "999"},
    )
    assert bad.status_code == 400

    assert client.post(f"{url}/roteiro/aprovar", data={"versao": 2}, follow_redirects=False).status_code == 303
    assert db.obter_projeto(p["id"])["status"] == "aprovado"

    client.post(f"{url}/roteiro/rejeitar", data={"versao": 2, "comentario": "refaz"}, follow_redirects=False)
    assert db.obter_projeto(p["id"])["status"] == "gerando_roteiro"


def test_fantasia_padrao_usa_pipoca_oficial() -> None:
    from pipoca.omniroute.scriptwriter import montar_prompt_usuario
    from pipoca.web.app import FANTASIAS_SUGERIDAS

    prompt = montar_prompt_usuario(tema="Curiosidade", tom="divertido", duracao_alvo=45, fantasia=None)
    assert "nenhuma" in prompt.lower()
    assert FANTASIAS_SUGERIDAS[0][0] == "nenhuma"


