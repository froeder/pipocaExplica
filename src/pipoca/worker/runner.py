"""Worker em background baseado em SQLite (um vídeo por vez, sem Redis/Celery)."""

from __future__ import annotations

import logging
import signal
import sys
import time
from datetime import datetime, time as dt_time
from typing import Callable

from pipoca.config import Settings, get_settings
from pipoca.db.database import AI_JOB_TYPES, HEAVY_RENDER_JOB_TYPES, Database, utc_now_iso
from pipoca.omniroute.health import OmniRouteStatus, check_omniroute_sync
from pipoca.worker.cleanup import limpar_intermediarios_expirados

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("pipoca.worker")


def _parse_hhmm(raw: str) -> dt_time | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) != 2:
        return None
    try:
        return dt_time(hour=int(parts[0]), minute=int(parts[1]))
    except ValueError:
        return None


def esta_na_janela_render(inicio: str, fim: str, agora: datetime | None = None) -> bool:
    """Retorna True se o horário atual estiver dentro da janela (ou se nenhuma janela estiver configurada)."""
    t_inicio = _parse_hhmm(inicio)
    t_fim = _parse_hhmm(fim)
    if not t_inicio or not t_fim:
        return True
    atual = (agora or datetime.now()).time().replace(second=0, microsecond=0)
    if t_inicio <= t_fim:
        return t_inicio <= atual <= t_fim
    # Janela que cruza a meia-noite (ex.: 22:00 até 06:00)
    return atual >= t_inicio or atual <= t_fim


def process_one_job(
    db: Database,
    settings: Settings,
    omniroute_checker: Callable[[Settings], OmniRouteStatus] = check_omniroute_sync,
    now_provider: Callable[[], datetime] = datetime.now,
) -> str | None:
    """Pega e processa um único job da fila. Retorna o status final ou None se a fila estiver vazia."""
    job = db.pegar_proximo_job()
    if not job:
        return None

    job_id = int(job["id"])
    tipo = str(job["tipo"])
    projeto_id = int(job["projeto_id"])
    runtime_cfg = db.obter_configuracoes(settings)

    if tipo in AI_JOB_TYPES:
        omni = omniroute_checker(settings)
        if not omni.online:
            logger.info(
                "Job #%s (%s) adiado: OmniRoute offline (%s). Nova tentativa em %ss.",
                job_id,
                tipo,
                omni.detail,
                settings.omniroute_retry_interval,
            )
            db.marcar_job_aguardando_omniroute(job_id, retry_seconds=settings.omniroute_retry_interval)
            return "aguardando_omniroute"

    if tipo in HEAVY_RENDER_JOB_TYPES:
        inicio = runtime_cfg.get("render_janela_inicio", "")
        fim = runtime_cfg.get("render_janela_fim", "")
        if not esta_na_janela_render(inicio, fim, now_provider()):
            logger.info(
                "Job #%s (render) fora da janela (%s-%s); reagendado.",
                job_id,
                inicio,
                fim,
            )
            db.marcar_job_aguardando_janela(job_id, retry_seconds=300)
            return "aguardando_janela"

    start = time.perf_counter()
    try:
        # Handlers específicos de cada etapa serão plugados nas Etapas 2–5.
        raise NotImplementedError(
            f"Executor da etapa '{tipo}' ainda não implementado nesta versão (Etapa 1)."
        )
    except Exception as exc:
        duracao_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("Job #%s (%s, projeto #%s) falhou: %s", job_id, tipo, projeto_id, exc)
        db.falhar_job(job_id, str(exc), duracao_ms=duracao_ms)
        return "erro"


def run_worker() -> None:
    settings = get_settings()
    settings.ensure_data_dirs()
    db = Database(settings.db_path)

    recuperados = db.recuperar_jobs_interrompidos()
    if recuperados:
        logger.info("Recuperados %s job(s) interrompido(s) de execução anterior.", recuperados)

    stop_requested = False

    def _handle_signal(signum: int, _frame) -> None:
        nonlocal stop_requested
        logger.info("Sinal %s recebido; encerrando worker...", signum)
        stop_requested = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    logger.info(
        "Worker Pipoca Explica iniciado (DATA_DIR=%s, RENDER_PARALELO=%s).",
        settings.data_dir,
        settings.render_paralelo,
    )

    last_cleanup = 0.0
    while not stop_requested:
        db.registrar_worker_state("heartbeat", utc_now_iso())

        now_mono = time.monotonic()
        if now_mono - last_cleanup >= 3600:
            runtime_cfg = db.obter_configuracoes(settings)
            try:
                dias = max(1, int(runtime_cfg.get("limpeza_dias", str(settings.limpeza_dias))))
            except ValueError:
                dias = settings.limpeza_dias
            limpar_intermediarios_expirados(db, settings.data_dir, dias)
            last_cleanup = now_mono

        resultado = process_one_job(db, settings)
        if resultado is None:
            time.sleep(settings.worker_poll_interval)

    logger.info("Worker encerrado com segurança.")


if __name__ == "__main__":
    run_worker()
