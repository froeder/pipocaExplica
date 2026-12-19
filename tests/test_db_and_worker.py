"""Testes da camada SQLite WAL, fila do worker, OmniRoute offline e limpeza automática."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipoca.config import get_settings
from pipoca.db.database import Database
from pipoca.omniroute.health import OmniRouteStatus
from pipoca.worker.cleanup import limpar_intermediarios_expirados
from pipoca.worker.runner import esta_na_janela_render, process_one_job


def _make_settings(tmp_path: Path):
    base = get_settings()
    return replace(
        base,
        data_dir=tmp_path / "data",
        omniroute_retry_interval=600,
    )


def test_sqlite_usa_modo_wal(tmp_path: Path) -> None:
    db = Database(tmp_path / "pipoca.db")
    with db.session() as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert str(mode).lower() == "wal"


def test_worker_recupera_jobs_interrompidos_no_boot(tmp_path: Path) -> None:
    db = Database(tmp_path / "pipoca.db")
    proj = db.criar_projeto("Como funciona um foguete?", enfileirar_roteiro=True)
    claimed = db.pegar_proximo_job()
    assert claimed is not None
    assert claimed["status"] == "em_andamento"

    # Simula queda do worker e reinício
    recuperados = db.recuperar_jobs_interrompidos()
    assert recuperados == 1

    jobs = db.listar_jobs_projeto(proj["id"])
    assert jobs[0]["status"] == "na_fila"


def test_job_ia_fica_aguardando_omniroute_quando_offline(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    proj = db.criar_projeto("Por que o gelo flutua?", enfileirar_roteiro=True)

    offline = lambda _s: OmniRouteStatus(online=False, latency_ms=None, detail="Desligado à noite")
    resultado = process_one_job(db, cfg, omniroute_checker=offline)

    assert resultado == "aguardando_omniroute"
    jobs = db.listar_jobs_projeto(proj["id"])
    assert jobs[0]["status"] == "aguardando_omniroute"
    assert jobs[0]["proximo_retry_em"] is not None


def test_render_respeita_janela_e_nao_depende_do_omniroute(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.salvar_configuracoes({"render_janela_inicio": "10:00", "render_janela_fim": "22:00"})
    proj = db.criar_projeto("Teste janela", enfileirar_roteiro=False)
    db.enfileirar_job(proj["id"], tipo="render")

    def omni_nao_deve_ser_chamado(_s):
        raise AssertionError("Render não deveria consultar o OmniRoute")

    madrugada = lambda: datetime(2026, 12, 19, 3, 30)
    resultado = process_one_job(db, cfg, omniroute_checker=omni_nao_deve_ser_chamado, now_provider=madrugada)

    assert resultado == "aguardando_janela"
    assert esta_na_janela_render("10:00", "22:00", datetime(2026, 12, 19, 15, 0)) is True
    assert esta_na_janela_render("22:00", "06:00", datetime(2026, 12, 19, 23, 30)) is True
    assert esta_na_janela_render("22:00", "06:00", datetime(2026, 12, 19, 12, 0)) is False


def test_limpeza_automatica_remove_apenas_intermediarios_antigos(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    proj = db.criar_projeto("Vídeo aprovado antigo", enfileirar_roteiro=False)

    antigo_iso = (datetime.now(timezone.utc) - timedelta(days=10)).replace(microsecond=0).isoformat()
    with db.session(write=True) as conn:
        conn.execute(
            "UPDATE projetos SET aprovado_final_em = ? WHERE id = ?",
            (antigo_iso, proj["id"]),
        )

    proj_dir = cfg.data_dir / "projetos" / str(proj["id"])
    (proj_dir / "cenas").mkdir(parents=True)
    (proj_dir / "audios").mkdir(parents=True)
    (proj_dir / "cenas" / "cena1.mp4").write_bytes(b"temp")
    (proj_dir / "audios" / "cena1.wav").write_bytes(b"temp")
    final_mp4 = proj_dir / "final.mp4"
    final_mp4.write_bytes(b"video-final")

    removidos = limpar_intermediarios_expirados(db, cfg.data_dir, dias=7)
    assert removidos == 1
    assert not (proj_dir / "cenas").exists()
    assert not (proj_dir / "audios").exists()
    assert final_mp4.exists()
