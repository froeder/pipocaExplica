from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pipoca.audio.analise import (
    alinhar_transcricao_palavras,
    extrair_envelope_amplitude,
    obter_duracao_audio,
    transcrever_ou_fallback,
)
from pipoca.audio.tts import gerar_narracao_cena
from pipoca.config import Settings
from pipoca.db.database import Database
from pipoca.omniroute.client import OmniRouteErro, OmniRouteIndisponivel
from pipoca.omniroute.health import OmniRouteStatus
from pipoca.render.engine import _abertura_boca_no_instante
from pipoca.render.pipoca_rig import calcular_pose_pipoca
from pipoca.web.app import create_app
from pipoca.worker.producao import audio_cena_path, video_cena_path, video_final_path
from pipoca.worker.runner import process_one_job


def _gerar_mp3_fala_e_pausa(tmp_path: Path, nome: str = "sample.mp3") -> bytes:
    """Gera MP3 real de 1.6s: 0.9s com tom de 440Hz (fala) + 0.7s de silêncio (pausa)."""
    destino = tmp_path / nome
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=0.9",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=mono",
        "-filter_complex",
        "[1:a]atrim=0:0.7[sil];[0:a][sil]concat=n=2:v=0:a=1[out]",
        "-map",
        "[out]",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "64k",
        str(destino),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return destino.read_bytes()


def _roteiro_minimo_duas_cenas() -> dict:
    return {
        "titulo": "Por que o céu é azul?",
        "tema": "Por que o céu é azul?",
        "tom": "curioso",
        "gancho": "Já olhou pro céu hoje?",
        "cta": "Me segue para mais!",
        "cenas": [
            {
                "id": "abertura",
                "duracao_segundos": 2.0,
                "cenario": "ceu_estrelado",
                "expressao": "explicando",
                "titulo_topo": "Por que o céu é azul?",
                "subtitulo_topo": "Física simples",
                "narracao": "A luz do sol parece branca.",
                "objetos": [{"tipo": "estrela_brilho", "x": 0.75, "y": 0.30, "escala": 0.8}],
                "figurantes": [],
                "transicao_saida": "corte",
                "incerto": False,
                "nota_incerteza": None,
                "palavras_tempo": [],
            },
            {
                "id": "final",
                "duracao_segundos": 2.0,
                "cenario": "laboratorio",
                "expressao": "feliz",
                "titulo_topo": "Luz azul espalha mais!",
                "subtitulo_topo": "Dispersão",
                "narracao": "O azul se espalha no ar!",
                "objetos": [{"tipo": "lupa", "x": 0.35, "y": 0.35, "escala": 0.8}],
                "figurantes": [],
                "transicao_saida": "varredura",
                "incerto": False,
                "nota_incerteza": None,
                "palavras_tempo": [],
            },
        ],
    }


class FakeOmniClient:
    """Cliente OmniRoute determinístico para testes da Etapa 4 sem rede."""

    def __init__(
        self,
        mp3_bytes: bytes,
        *,
        falhar_transcricao: bool = False,
        indisponivel: bool = False,
    ) -> None:
        self.mp3_bytes = mp3_bytes
        self.falhar_transcricao = falhar_transcricao
        self.indisponivel = indisponivel
        self.chamadas_tts = 0
        self.chamadas_transcricao = 0

    def tts(self, texto: str, modelo: str, voz: str, projeto_id=None, formato: str = "mp3") -> bytes:
        if self.indisponivel:
            raise OmniRouteIndisponivel("offline de teste")
        self.chamadas_tts += 1
        return self.mp3_bytes

    def transcrever(self, audio_path: Path, modelo: str, projeto_id=None, idioma: str = "pt") -> dict:
        if self.indisponivel:
            raise OmniRouteIndisponivel("offline de teste")
        self.chamadas_transcricao += 1
        if self.falhar_transcricao:
            raise OmniRouteErro("modelo whisper indisponível")
        return {
            "text": "A luz do sol parece branca",
            "duration": 1.6,
            "words": [
                {"word": "A", "start": 0.05, "end": 0.15},
                {"word": "luz", "start": 0.16, "end": 0.32},
                {"word": "do", "start": 0.33, "end": 0.45},
                {"word": "sol", "start": 0.46, "end": 0.62},
                {"word": "parece", "start": 0.63, "end": 0.80},
                {"word": "branca", "start": 0.81, "end": 0.95},
            ],
        }


def _make_settings(tmp_path: Path) -> Settings:
    cfg = Settings(
        data_dir=tmp_path / "data",
        assets_dir=tmp_path / "assets",
        painel_senha="123",
        session_secret="segredo-teste-etapa4",
        omniroute_base_url="",
        omniroute_api_key="test-key",
        omniroute_timeout=30,
        omniroute_health_timeout=2,
        omniroute_retry_interval=10,
        modelo_roteiro="gpt-test",
        modelo_tts="tts-1",
        voz_pipoca="nova",
        modelo_transcricao="whisper-1",
        modelo_imagem="img-1",
        render_paralelo_raw="1",
        render_paralelo=1,
        render_janela_inicio="",
        render_janela_fim="",
        limpeza_dias=7,
        trilha_padrao="nenhuma",
        worker_poll_interval=1,
    )
    cfg.ensure_data_dirs()
    return cfg


def test_cache_tts_evita_chamada_repetida_e_forcar_regenera(tmp_path: Path) -> None:
    mp3 = _gerar_mp3_fala_e_pausa(tmp_path)
    fake = FakeOmniClient(mp3)
    cache_dir = tmp_path / "cache_tts"
    destino1 = tmp_path / "cena1.mp3"
    destino2 = tmp_path / "cena2.mp3"

    _, hit1 = gerar_narracao_cena(
        fake,
        texto="A luz do sol parece branca.",
        modelo="tts-1",
        voz="nova",
        cache_dir=cache_dir,
        destino_path=destino1,
    )
    assert not hit1
    assert fake.chamadas_tts == 1
    assert destino1.read_bytes() == mp3

    _, hit2 = gerar_narracao_cena(
        fake,
        texto="  A luz   do sol parece branca. ",
        modelo="tts-1",
        voz="nova",
        cache_dir=cache_dir,
        destino_path=destino2,
    )
    assert hit2
    assert fake.chamadas_tts == 1
    assert destino2.read_bytes() == mp3

    _, hit3 = gerar_narracao_cena(
        fake,
        texto="A luz do sol parece branca.",
        modelo="tts-1",
        voz="nova",
        cache_dir=cache_dir,
        destino_path=destino2,
        forcar=True,
    )
    assert not hit3
    assert fake.chamadas_tts == 2


def test_envelope_amplitude_e_sincronia_boca_fala_vs_pausa(tmp_path: Path) -> None:
    mp3 = _gerar_mp3_fala_e_pausa(tmp_path)
    audio_path = tmp_path / "fala_pausa.mp3"
    audio_path.write_bytes(mp3)

    dur = obter_duracao_audio(audio_path)
    assert 1.3 <= dur <= 2.0

    envelope = extrair_envelope_amplitude(audio_path, fps=30)
    assert len(envelope) >= 35

    abertura_fala = _abertura_boca_no_instante(0.45, envelope, None, fps=30)
    abertura_pausa = _abertura_boca_no_instante(1.35, envelope, None, fps=30)
    assert abertura_fala > 0.5
    assert abertura_pausa < 0.1

    pose_falando = calcular_pose_pipoca(
        0.45,
        1.6,
        540.0,
        1715.0,
        "animada",
        "nenhuma",
        [],
        falando=True,
        abertura_boca_override=abertura_fala,
    )
    pose_pausa = calcular_pose_pipoca(
        1.35,
        1.6,
        540.0,
        1715.0,
        "animada",
        "nenhuma",
        [],
        falando=True,
        abertura_boca_override=abertura_pausa,
    )
    assert pose_falando.abertura_boca > 0.5
    assert pose_pausa.abertura_boca < 0.1


def test_alinhamento_transcricao_e_fallback_por_amplitude(tmp_path: Path) -> None:
    mp3 = _gerar_mp3_fala_e_pausa(tmp_path)
    audio_path = tmp_path / "teste.mp3"
    audio_path.write_bytes(mp3)
    envelope = extrair_envelope_amplitude(audio_path, fps=30)

    # Alinhamento preserva pontuação da narração original
    palavras = alinhar_transcricao_palavras(
        "A luz do sol parece branca!",
        {
            "words": [
                {"word": "A", "start": 0.05, "end": 0.15},
                {"word": "luz", "start": 0.16, "end": 0.30},
                {"word": "do", "start": 0.31, "end": 0.42},
                {"word": "sol", "start": 0.43, "end": 0.58},
                {"word": "parece", "start": 0.59, "end": 0.78},
                {"word": "branca", "start": 0.79, "end": 0.92},
            ]
        },
        duracao_s=1.6,
    )
    assert [p.palavra for p in palavras] == ["A", "luz", "do", "sol", "parece", "branca!"]
    assert palavras[0].inicio < palavras[-1].fim <= 1.6

    # Fallback quando a transcrição falha no OmniRoute
    fake_falha = FakeOmniClient(mp3, falhar_transcricao=True)
    palavras_fb, origem = transcrever_ou_fallback(
        fake_falha,
        audio_path=audio_path,
        narracao="A luz do sol parece branca!",
        modelo="whisper-1",
        duracao_s=1.6,
        envelope=envelope,
    )
    assert origem == "amplitude_fallback"
    assert len(palavras_fb) == 6
    assert palavras_fb[0].palavra == "A"
    assert palavras_fb[-1].palavra == "branca!"
    assert all(p.fim > p.inicio for p in palavras_fb)


def test_pipeline_producao_completo_e_refazer_cena_isolada(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    db = Database(cfg.db_path)
    mp3 = _gerar_mp3_fala_e_pausa(tmp_path)
    fake = FakeOmniClient(mp3)

    pid = db.criar_projeto("Por que o céu é azul?", duracao_alvo=30)["id"]
    # Cancela/conclui o job inicial de roteiro, pois o roteiro já será injetado e aprovado no teste
    for j in db.listar_jobs_projeto(pid):
        if j["tipo"] == "roteiro":
            db.concluir_job(j["id"], 1)
    vnum = db.salvar_versao_roteiro(pid, _roteiro_minimo_duas_cenas(), origem="llm")["versao"]
    db.aprovar_versao_roteiro(pid, vnum)
    db.enfileirar_producao(pid, ["abertura", "final"])

    online = lambda _c: OmniRouteStatus(online=True, detail="ok", latency_ms=5)

    # Roda todos os jobs da fila (2 narracao + 2 transcricao + 1 render)
    resultados = []
    for _ in range(10):
        res = process_one_job(
            db, cfg, omniroute_checker=online, client_factory=lambda _c, _d: fake
        )
        if res is None:
            break
        resultados.append(res)

    assert resultados == ["concluido"] * 5
    projeto = db.obter_projeto(pid)
    assert projeto is not None and projeto["status"] == "concluido"

    vfinal = video_final_path(cfg.data_dir, pid)
    assert vfinal.is_file() and vfinal.stat().st_size > 10_000

    # Verifica com ffprobe que o vídeo final contém stream de vídeo E stream de áudio
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(vfinal),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    tipos = {s["codec_type"] for s in json.loads(probe.stdout)["streams"]}
    assert {"video", "audio"}.issubset(tipos)

    # Verifica que palavras_tempo foi salvo no roteiro aprovado
    aprovada = db.obter_versao_aprovada(pid)
    assert aprovada is not None
    cenas_salvas = json.loads(aprovada["conteudo_json"])["cenas"]
    assert len(cenas_salvas[0]["palavras_tempo"]) == 6
    assert len(cenas_salvas[1]["palavras_tempo"]) == 6

    # Refazer render apenas da cena 0 não altera o MP4 da cena 1
    cena1_mp4 = video_cena_path(cfg.data_dir, pid, 1, "final")
    mtime_cena1_antes = cena1_mp4.stat().st_mtime_ns
    db.enfileirar_refazer_render_cena(pid, 0, "abertura")
    assert (
        process_one_job(db, cfg, omniroute_checker=online, client_factory=lambda _c, _d: fake)
        == "concluido"
    )
    assert cena1_mp4.stat().st_mtime_ns == mtime_cena1_antes
    assert vfinal.is_file()

    # Refazer voz apenas da cena 1 chama TTS novamente (forcar=True) + transcricao + render cena 1
    tts_antes = fake.chamadas_tts
    db.enfileirar_refazer_voz_cena(pid, 1, "final")
    for _ in range(3):
        assert (
            process_one_job(db, cfg, omniroute_checker=online, client_factory=lambda _c, _d: fake)
            == "concluido"
        )
    assert fake.chamadas_tts == tts_antes + 1
    assert db.obter_projeto(pid)["status"] == "concluido"


def test_rotas_web_producao_e_teste_de_voz(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    mp3 = _gerar_mp3_fala_e_pausa(tmp_path)
    fake = FakeOmniClient(mp3)
    app = create_app(cfg, client_factory=lambda _c, _d: fake)
    db: Database = app.state.db

    pid = db.criar_projeto("Por que o céu é azul?", duracao_alvo=30)["id"]
    vnum = db.salvar_versao_roteiro(pid, _roteiro_minimo_duas_cenas(), origem="llm")["versao"]
    db.aprovar_versao_roteiro(pid, vnum)

    # Cria áudio de teste da cena 0 para validar o endpoint de streaming
    ap0 = audio_cena_path(cfg.data_dir, pid, 0, "abertura")
    ap0.parent.mkdir(parents=True, exist_ok=True)
    ap0.write_bytes(mp3)

    client = TestClient(app)
    r_login = client.post("/login", data={"senha": "123"}, follow_redirects=False)
    assert r_login.status_code == 303

    # 1. Configurações mostra botão de testar voz
    r_cfg = client.get("/configuracoes")
    assert r_cfg.status_code == 200
    assert "Testar voz da Pipoca" in r_cfg.text

    # 2. Endpoint /api/tts-teste devolve MP3
    r_tts = client.post(
        "/api/tts-teste",
        data={"texto": "Oi! Eu sou a Pipoca!", "modelo_tts": "tts-1", "voz_pipoca": "nova"},
    )
    assert r_tts.status_code == 200
    assert r_tts.headers["content-type"].startswith("audio/mpeg")
    assert r_tts.content == mp3

    # 3. OmniRoute indisponível -> 503
    fake.indisponivel = True
    r_tts_off = client.post("/api/tts-teste", data={"texto": "Oi"})
    assert r_tts_off.status_code == 503
    fake.indisponivel = False

    # 4. Tela de Produção mostra cenas, player e botões
    r_prod = client.get(f"/projetos/{pid}/producao")
    assert r_prod.status_code == 200
    assert "Refazer voz desta cena" in r_prod.text
    assert f"/projetos/{pid}/cenas/0/audio" in r_prod.text

    # 5. Streaming de áudio da cena 0
    r_audio = client.get(f"/projetos/{pid}/cenas/0/audio")
    assert r_audio.status_code == 200
    assert r_audio.headers["content-type"].startswith("audio/mpeg")
    assert r_audio.content == mp3

    # 6. Botões de iniciar produção, refazer voz e refazer render enfileiram jobs
    r_ref_voz = client.post(f"/projetos/{pid}/cenas/0/refazer-voz", follow_redirects=False)
    assert r_ref_voz.status_code == 303
    r_ref_ren = client.post(f"/projetos/{pid}/cenas/0/refazer-render", follow_redirects=False)
    assert r_ref_ren.status_code == 303
    tipos_enfileirados = [j["tipo"] for j in db.listar_jobs_projeto(pid)]
    assert "narracao" in tipos_enfileirados
    assert "transcricao" in tipos_enfileirados
    assert "render" in tipos_enfileirados
