"""Worker em background baseado em SQLite (um vídeo por vez, sem Redis/Celery)."""

from __future__ import annotations

import json
import logging
import signal
import sys
import time
from datetime import datetime, time as dt_time
from typing import Callable

from pipoca.config import Settings, get_settings
from pipoca.db.database import AI_JOB_TYPES, HEAVY_RENDER_JOB_TYPES, Database, utc_now_iso
from pipoca.omniroute.client import OmniRouteClient, OmniRouteIndisponivel
from pipoca.omniroute.health import OmniRouteStatus, check_omniroute_sync
from pipoca.omniroute.scriptwriter import gerar_roteiro
from pipoca.omniroute.diretor import dirigir_cena
from pipoca.omniroute.fundos import gerar_fundo_seguro, resolver_modelo_fundo
from pipoca.omniroute.svg_artist import gerar_svgs_cena, gerar_svgs_elementos_cenario
from pipoca.worker.cleanup import limpar_intermediarios_expirados
from pipoca.worker.producao import executar_narracao, executar_render, executar_transcricao
from pipoca.worker.publicacao import (
    executar_capa,
    executar_publicacao,
    gerar_metadados_publicacao,
    gerar_imagem_apoio_cena,
    imagem_apoio_path,
)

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
    client_factory: Callable[[Settings, Database], OmniRouteClient] = OmniRouteClient,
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
        if tipo == "roteiro":
            executar_roteiro(db, settings, job, runtime_cfg, client_factory)
        elif tipo == "ilustracoes":
            executar_ilustracoes(db, settings, job, runtime_cfg, client_factory)
        elif tipo == "narracao":
            executar_narracao(db, settings, job, runtime_cfg, client_factory)
        elif tipo == "transcricao":
            executar_transcricao(db, settings, job, runtime_cfg, client_factory)
        elif tipo == "render":
            executar_render(db, settings, job, runtime_cfg)
        elif tipo == "capa":
            executar_capa(db, settings, job, runtime_cfg, client_factory)
        elif tipo == "publicacao":
            executar_publicacao(db, settings, job, runtime_cfg, client_factory)
        else:
            raise NotImplementedError(f"Executor da etapa '{tipo}' ainda não implementado.")
    except OmniRouteIndisponivel as exc:
        logger.info("Job #%s (%s) adiado: %s", job_id, tipo, exc)
        db.marcar_job_aguardando_omniroute(job_id, retry_seconds=settings.omniroute_retry_interval)
        return "aguardando_omniroute"
    except Exception as exc:
        duracao_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("Job #%s (%s, projeto #%s) falhou: %s", job_id, tipo, projeto_id, exc)
        db.falhar_job(job_id, str(exc), duracao_ms=duracao_ms)
        if tipo in ("roteiro", "narracao", "transcricao", "render", "capa", "publicacao"):
            db.atualizar_status_projeto(projeto_id, "erro")
        return "erro"

    db.concluir_job(job_id, int((time.perf_counter() - start) * 1000))
    if tipo == "render":
        try:
            projeto = db.obter_projeto(projeto_id) or {}
            if not projeto.get("descricao_publicacao"):
                gerar_metadados_publicacao(db, settings, projeto_id, runtime_cfg, client_factory)
        except Exception as exc:  # melhor esforço: nunca quebra o render
            logger.info("Metadados automáticos ignorados (projeto #%s): %s", projeto_id, exc)
    if tipo in ("render", "capa", "publicacao") and not db.tem_jobs_pendentes(projeto_id):
        db.atualizar_status_projeto(projeto_id, "concluido")
    return "concluido"


def executar_roteiro(
    db: Database,
    settings: Settings,
    job: dict,
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient] = OmniRouteClient,
) -> None:
    projeto_id = int(job["projeto_id"])
    projeto = db.obter_projeto(projeto_id)
    if not projeto:
        raise RuntimeError(f"Projeto #{projeto_id} não encontrado.")
    payload = json.loads(job.get("payload_json") or "{}")
    comentario = payload.get("comentario")
    roteiro_anterior = None
    if comentario:
        base = db.obter_versao_roteiro(projeto_id, payload.get("base_versao"))
        roteiro_anterior = base["conteudo_json"] if base else None

    roteiro = gerar_roteiro(
        client_factory(settings, db),
        modelo=runtime_cfg.get("modelo_roteiro") or settings.modelo_roteiro,
        tema=projeto["tema"],
        tom=projeto["tom"],
        duracao_alvo=int(projeto["duracao_alvo"]),
        fantasia=projeto["fantasia"],
        comentario=comentario,
        roteiro_anterior=roteiro_anterior,
        projeto_id=projeto_id,
    )
    db.salvar_versao_roteiro(
        projeto_id,
        roteiro.model_dump(mode="json"),
        origem="llm",
        comentario_revisao=None,
    )


def executar_ilustracoes(
    db: Database,
    settings: Settings,
    job: dict,
    runtime_cfg: dict[str, str],
    client_factory: Callable[[Settings, Database], OmniRouteClient] = OmniRouteClient,
) -> None:
    projeto_id = int(job["projeto_id"])
    projeto = db.obter_projeto(projeto_id)
    if not projeto:
        raise RuntimeError(f"Projeto #{projeto_id} não encontrado.")
    payload = json.loads(job.get("payload_json") or "{}")
    versao_num = payload.get("versao")
    cena_idx = payload.get("cena_idx")
    forcar = bool(payload.get("forcar", False))
    so_fundo = bool(payload.get("so_fundo", False))

    versao_row = db.obter_versao_roteiro(projeto_id, versao_num)
    if not versao_row:
        raise RuntimeError(f"Nenhuma versão de roteiro encontrada para o projeto #{projeto_id}.")

    roteiro = json.loads(versao_row["conteudo_json"])
    cenas = roteiro.get("cenas") or []
    indices = [int(cena_idx)] if cena_idx is not None else list(range(len(cenas)))
    client = client_factory(settings, db)
    modelo = runtime_cfg.get("modelo_roteiro") or settings.modelo_roteiro
    modelo_fundo = resolver_modelo_fundo(runtime_cfg, settings)

    tom = str(roteiro.get("tom") or "curioso")
    total = 0
    cache_ambiente: dict[str, str] = {}
    # Pré-carrega fundos já existentes no projeto para reuso por ambiente_id.
    for c in cenas:
        amb = (c.get("ambiente_id") or "").strip()
        fi = (c.get("fundo_img") or "").strip()
        if amb and fi:
            cache_ambiente.setdefault(amb, fi)

    for idx in indices:
        if not (0 <= idx < len(cenas)):
            continue
        cena = cenas[idx]

        if not so_fundo:
            # 1) Diretor de animação: um prompt dedicado só para cenário, objetos e movimento.
            ambiente_anterior = None
            if idx > 0:
                prev = cenas[idx - 1]
                if prev.get("ambiente_id") and prev.get("prompt_fundo"):
                    ambiente_anterior = {
                        "ambiente_id": str(prev["ambiente_id"]),
                        "prompt_fundo": str(prev["prompt_fundo"]),
                    }
            if forcar or not cena.get("direcao_ok"):
                cena = dirigir_cena(
                    client,
                    modelo=modelo,
                    tema=projeto["tema"],
                    tom=tom,
                    cena=cena,
                    projeto_id=projeto_id,
                    ambiente_anterior=ambiente_anterior,
                )
                cenas[idx] = cena
                total += 1
            # 2) SVGs exclusivos dos objetos e dos elementos de cenário desta cena.
            total += gerar_svgs_cena(
                client, modelo=modelo, tema=projeto["tema"], cena=cena, projeto_id=projeto_id, forcar=forcar
            )
            total += gerar_svgs_elementos_cenario(
                client, modelo=modelo, tema=projeto["tema"], cena=cena, projeto_id=projeto_id, forcar=forcar
            )

        # 3) Fundo gerado por imagem (não trava o job se falhar; OmniRoute offline propaga).
        precisa_fundo = forcar or so_fundo or not (cena.get("fundo_img") or "").strip()
        aviso_fundo = None
        if precisa_fundo:
            rel, aviso_fundo = gerar_fundo_seguro(
                client,
                settings,
                cena,
                projeto_id=projeto_id,
                modelo=modelo_fundo,
                forcar=forcar or so_fundo,
                cache_ambiente=cache_ambiente,
            )
            cena["fundo_img"] = rel
            if rel:
                total += 1
        elif cena.get("ambiente_id") and cena.get("fundo_img"):
            cache_ambiente.setdefault(str(cena["ambiente_id"]), str(cena["fundo_img"]))

        # 3b) Imagem de apoio (opcional; falhas não travam o job).
        pa = (cena.get("prompt_apoio") or "").strip()
        if pa and not so_fundo:
            dest_apoio = imagem_apoio_path(settings.data_dir, projeto_id, idx, str(cena.get("id")))
            if forcar or not dest_apoio.is_file() or not cena.get("imagem_apoio"):
                try:
                    res = gerar_imagem_apoio_cena(client, pa, modelo_fundo, dest_apoio, projeto_id)
                    if res:
                        cena["imagem_apoio"] = dest_apoio.relative_to(settings.data_dir).as_posix()
                        total += 1
                except OmniRouteIndisponivel:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Imagem de apoio falhou (cena %s): %s", idx, exc)

        avisos = [
            a
            for a in (cena.get("avisos_visuais") or [])
            if a.startswith("Diretor") or a.startswith("Fundo")
        ]
        if not so_fundo:
            avisos = [a for a in avisos if a.startswith("Diretor")]
            sem_svg = [o.get("label") or o.get("tipo") for o in (cena.get("objetos") or []) if not o.get("svg")]
            if sem_svg:
                avisos.append("Sem desenho próprio (vai usar ícone do catálogo): " + ", ".join(map(str, sem_svg)))
            el_sem_svg = sum(1 for e in (cena.get("elementos_cenario") or []) if not e.get("svg"))
            if el_sem_svg:
                avisos.append(f"{el_sem_svg} elemento(s) de cenário sem desenho (não vão aparecer).")
        if aviso_fundo:
            avisos = [a for a in avisos if not a.startswith("Fundo")]
            avisos.append(aviso_fundo)
        elif not precisa_fundo:
            # Mantém avisos de Fundo anteriores se não tentamos gerar de novo.
            avisos.extend(
                a for a in (cena.get("avisos_visuais") or []) if a.startswith("Fundo") and a not in avisos
            )
        cena["avisos_visuais"] = avisos
        # Salva a cada cena: se o OmniRoute cair no meio, o que já foi feito não se perde.
        db.atualizar_conteudo_versao_roteiro(int(versao_row["id"]), roteiro)

    logger.info("Direção + ilustrações concluídas (projeto #%s): %s atualização(ões).", projeto_id, total)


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
