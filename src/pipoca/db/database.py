"""Camada SQLite (modo WAL) compartilhada entre os serviços web e worker."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from pipoca.config import Settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projetos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tema TEXT NOT NULL,
    tom TEXT NOT NULL DEFAULT 'curioso',
    duracao_alvo INTEGER NOT NULL DEFAULT 45,
    fantasia TEXT,
    status TEXT NOT NULL DEFAULT 'rascunho',
    titulo_publicacao TEXT,
    descricao_publicacao TEXT,
    hashtags_publicacao TEXT,
    capa_escolhida TEXT,
    video_final_path TEXT,
    aprovado_final_em TEXT,
    intermediarios_limpos_em TEXT,
    duracao_ultimo_render_ms INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roteiro_versoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    versao INTEGER NOT NULL,
    conteudo_json TEXT NOT NULL,
    comentario_revisao TEXT,
    aprovado INTEGER NOT NULL DEFAULT 0,
    origem TEXT NOT NULL DEFAULT 'llm',
    created_at TEXT NOT NULL,
    UNIQUE(projeto_id, versao)
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    tipo TEXT NOT NULL,
    cena_id INTEGER,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'na_fila',
    tentativas INTEGER NOT NULL DEFAULT 0,
    erro_mensagem TEXT,
    proximo_retry_em TEXT,
    duracao_ms INTEGER,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_jobs_status_retry
    ON jobs (status, proximo_retry_em, created_at);

CREATE INDEX IF NOT EXISTS idx_jobs_projeto
    ON jobs (projeto_id, created_at DESC);

CREATE TABLE IF NOT EXISTS omniroute_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER REFERENCES projetos(id) ON DELETE SET NULL,
    tarefa TEXT NOT NULL,
    modelo TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    sucesso INTEGER NOT NULL,
    duracao_ms INTEGER NOT NULL,
    erro_mensagem TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_omniroute_logs_created
    ON omniroute_logs (created_at DESC);

CREATE TABLE IF NOT EXISTS configuracoes (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS worker_state (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

AI_JOB_TYPES = frozenset({"roteiro", "ilustracoes", "narracao", "transcricao", "capa", "publicacao"})
HEAVY_RENDER_JOB_TYPES = frozenset({"render"})

CONFIG_KEYS = (
    "modelo_roteiro",
    "modelo_tts",
    "voz_pipoca",
    "modelo_transcricao",
    "modelo_imagem",
    "modelo_imagem_fundo",
    "trilha_padrao",
    "render_janela_inicio",
    "render_janela_fim",
    "limpeza_dias",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def utc_after_seconds_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


class Database:
    """Wrapper leve em torno de sqlite3 configurado para WAL + concorrência entre processos."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    @contextmanager
    def session(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE;")
            yield conn
            if write and conn.in_transaction:
                conn.execute("COMMIT;")
        except Exception:
            if write and conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.session(write=False) as conn:
            conn.executescript(SCHEMA_SQL)
            colunas = {row["name"] for row in conn.execute("PRAGMA table_info(projetos)").fetchall()}
            novas_colunas = {
                "titulo_publicacao": "TEXT",
                "descricao_publicacao": "TEXT",
                "hashtags_publicacao": "TEXT",
                "capa_escolhida": "TEXT",
                "video_final_path": "TEXT",
                "aprovado_final_em": "TEXT",
                "intermediarios_limpos_em": "TEXT",
                "duracao_ultimo_render_ms": "INTEGER",
            }
            for coluna, tipo in novas_colunas.items():
                if coluna not in colunas:
                    conn.execute(f"ALTER TABLE projetos ADD COLUMN {coluna} {tipo}")

    def ping(self) -> bool:
        try:
            with self.session() as conn:
                row = conn.execute("SELECT 1 AS ok").fetchone()
                return bool(row and row["ok"] == 1)
        except sqlite3.Error:
            return False

    # --- Projetos ---

    def criar_projeto(
        self,
        tema: str,
        tom: str = "curioso",
        duracao_alvo: int = 45,
        fantasia: str | None = None,
        enfileirar_roteiro: bool = True,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        fantasia_clean = (fantasia or "").strip() or None
        status = "gerando_roteiro" if enfileirar_roteiro else "rascunho"
        with self.session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO projetos (tema, tom, duracao_alvo, fantasia, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tema.strip(), tom.strip() or "curioso", duracao_alvo, fantasia_clean, status, now, now),
            )
            projeto_id = int(cur.lastrowid)
            if enfileirar_roteiro:
                conn.execute(
                    """
                    INSERT INTO jobs (projeto_id, tipo, status, created_at)
                    VALUES (?, 'roteiro', 'na_fila', ?)
                    """,
                    (projeto_id, now),
                )
            row = conn.execute("SELECT * FROM projetos WHERE id = ?", (projeto_id,)).fetchone()
            return dict(row)

    def listar_projetos(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM roteiro_versoes rv WHERE rv.projeto_id = p.id) AS total_versoes,
                       (SELECT j.status FROM jobs j WHERE j.projeto_id = p.id ORDER BY j.id DESC LIMIT 1) AS ultimo_job_status,
                       (SELECT j.tipo FROM jobs j WHERE j.projeto_id = p.id ORDER BY j.id DESC LIMIT 1) AS ultimo_job_tipo
                FROM projetos p
                ORDER BY p.created_at DESC, p.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def obter_projeto(self, projeto_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute("SELECT * FROM projetos WHERE id = ?", (projeto_id,)).fetchone()
            return dict(row) if row else None

    def excluir_projeto(self, projeto_id: int) -> bool:
        """Remove o projeto; versões e jobs saem em cascata e os logs ficam sem projeto."""
        with self.session(write=True) as conn:
            cur = conn.execute("DELETE FROM projetos WHERE id = ?", (projeto_id,))
            return cur.rowcount > 0

    def atualizar_status_projeto(self, projeto_id: int, status: str) -> None:
        with self.session(write=True) as conn:
            conn.execute(
                "UPDATE projetos SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now_iso(), projeto_id),
            )

    def atualizar_publicacao(
        self,
        projeto_id: int,
        *,
        titulo: str | None = None,
        descricao: str | None = None,
        hashtags: str | None = None,
        capa_escolhida: str | None = None,
    ) -> None:
        campos: dict[str, str] = {}
        if titulo is not None:
            campos["titulo_publicacao"] = titulo
        if descricao is not None:
            campos["descricao_publicacao"] = descricao
        if hashtags is not None:
            campos["hashtags_publicacao"] = hashtags
        if capa_escolhida is not None:
            campos["capa_escolhida"] = capa_escolhida
        if not campos:
            return
        campos["updated_at"] = utc_now_iso()
        set_clause = ", ".join(f"{chave} = ?" for chave in campos)
        valores = list(campos.values()) + [projeto_id]
        with self.session(write=True) as conn:
            conn.execute(
                f"UPDATE projetos SET {set_clause} WHERE id = ?",
                valores,
            )

    def listar_versoes_roteiro(self, projeto_id: int) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM roteiro_versoes
                WHERE projeto_id = ?
                ORDER BY versao DESC
                """,
                (projeto_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def salvar_versao_roteiro(
        self,
        projeto_id: int,
        conteudo: dict[str, Any],
        origem: str = "llm",
        comentario_revisao: str | None = None,
        novo_status: str | None = "aguardando_aprovacao",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.session(write=True) as conn:
            atual = conn.execute(
                "SELECT COALESCE(MAX(versao), 0) AS v FROM roteiro_versoes WHERE projeto_id = ?",
                (projeto_id,),
            ).fetchone()["v"]
            cur = conn.execute(
                """
                INSERT INTO roteiro_versoes
                    (projeto_id, versao, conteudo_json, comentario_revisao, aprovado, origem, created_at)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    projeto_id,
                    int(atual) + 1,
                    json.dumps(conteudo, ensure_ascii=False),
                    comentario_revisao,
                    origem,
                    now,
                ),
            )
            if novo_status:
                conn.execute(
                    "UPDATE projetos SET status = ?, updated_at = ? WHERE id = ?",
                    (novo_status, now, projeto_id),
                )
            row = conn.execute("SELECT * FROM roteiro_versoes WHERE id = ?", (int(cur.lastrowid),)).fetchone()
            return dict(row)

    def obter_versao_roteiro(self, projeto_id: int, versao: int | None = None) -> dict[str, Any] | None:
        """Retorna a versão pedida ou, se omitida, a mais recente."""
        with self.session() as conn:
            if versao is None:
                row = conn.execute(
                    "SELECT * FROM roteiro_versoes WHERE projeto_id = ? ORDER BY versao DESC LIMIT 1",
                    (projeto_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM roteiro_versoes WHERE projeto_id = ? AND versao = ?",
                    (projeto_id, versao),
                ).fetchone()
            return dict(row) if row else None

    def obter_versao_aprovada(self, projeto_id: int) -> dict[str, Any] | None:
        """Retorna a versão aprovada do roteiro ou None se ainda não houver aprovação."""
        with self.session() as conn:
            row = conn.execute(
                """
                SELECT * FROM roteiro_versoes
                WHERE projeto_id = ? AND aprovado = 1
                ORDER BY versao DESC
                LIMIT 1
                """,
                (projeto_id,),
            ).fetchone()
            return dict(row) if row else None

    def atualizar_conteudo_versao_roteiro(self, versao_id: int, conteudo: dict[str, Any]) -> None:
        """Atualiza o JSON de uma versão existente (ex.: durações reais e palavras_tempo da produção)."""
        with self.session(write=True) as conn:
            conn.execute(
                "UPDATE roteiro_versoes SET conteudo_json = ? WHERE id = ?",
                (json.dumps(conteudo, ensure_ascii=False), versao_id),
            )

    def aprovar_versao_roteiro(self, projeto_id: int, versao: int) -> bool:
        with self.session(write=True) as conn:
            existe = conn.execute(
                "SELECT 1 FROM roteiro_versoes WHERE projeto_id = ? AND versao = ?",
                (projeto_id, versao),
            ).fetchone()
            if not existe:
                return False
            conn.execute("UPDATE roteiro_versoes SET aprovado = 0 WHERE projeto_id = ?", (projeto_id,))
            conn.execute(
                "UPDATE roteiro_versoes SET aprovado = 1 WHERE projeto_id = ? AND versao = ?",
                (projeto_id, versao),
            )
            conn.execute(
                "UPDATE projetos SET status = 'aprovado', updated_at = ? WHERE id = ?",
                (utc_now_iso(), projeto_id),
            )
            return True

    def registrar_rejeicao(self, projeto_id: int, versao: int, comentario: str) -> None:
        """Guarda o comentário na versão rejeitada e enfileira nova geração com esse feedback."""
        now = utc_now_iso()
        with self.session(write=True) as conn:
            conn.execute(
                "UPDATE roteiro_versoes SET comentario_revisao = ?, aprovado = 0 WHERE projeto_id = ? AND versao = ?",
                (comentario, projeto_id, versao),
            )
        self.solicitar_novo_roteiro(projeto_id, comentario=comentario, base_versao=versao)

    def solicitar_novo_roteiro(
        self,
        projeto_id: int,
        comentario: str | None = None,
        base_versao: int | None = None,
    ) -> dict[str, Any]:
        job = self.enfileirar_job(
            projeto_id,
            "roteiro",
            payload={"comentario": comentario, "base_versao": base_versao},
        )
        self.atualizar_status_projeto(projeto_id, "gerando_roteiro")
        return job

    # --- Fila de Jobs ---

    def enfileirar_job(
        self,
        projeto_id: int,
        tipo: str,
        cena_id: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO jobs (projeto_id, tipo, cena_id, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, 'na_fila', ?)
                """,
                (projeto_id, tipo, cena_id, json.dumps(payload or {}, ensure_ascii=False), now),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (int(cur.lastrowid),)).fetchone()
            return dict(row)

    def enfileirar_producao(self, projeto_id: int, cenas_ids: list[str]) -> list[dict[str, Any]]:
        """Enfileira narração + transcrição por cena e render final do projeto."""
        criados: list[dict[str, Any]] = []
        for idx, cid in enumerate(cenas_ids):
            criados.append(
                self.enfileirar_job(
                    projeto_id,
                    "narracao",
                    cena_id=idx + 1,
                    payload={"cena_idx": idx, "cena_str_id": cid, "forcar": False},
                )
            )
        for idx, cid in enumerate(cenas_ids):
            criados.append(
                self.enfileirar_job(
                    projeto_id,
                    "transcricao",
                    cena_id=idx + 1,
                    payload={"cena_idx": idx, "cena_str_id": cid},
                )
            )
        criados.append(
            self.enfileirar_job(
                projeto_id,
                "render",
                cena_id=None,
                payload={"modo": "completo"},
            )
        )
        self.atualizar_status_projeto(projeto_id, "produzindo")
        return criados

    def enfileirar_refazer_voz_cena(
        self, projeto_id: int, cena_idx: int, cena_str_id: str
    ) -> list[dict[str, Any]]:
        """Enfileira nova narração (sem cache), nova transcrição e re-render apenas de uma cena."""
        criados = [
            self.enfileirar_job(
                projeto_id,
                "narracao",
                cena_id=cena_idx + 1,
                payload={"cena_idx": cena_idx, "cena_str_id": cena_str_id, "forcar": True},
            ),
            self.enfileirar_job(
                projeto_id,
                "transcricao",
                cena_id=cena_idx + 1,
                payload={"cena_idx": cena_idx, "cena_str_id": cena_str_id},
            ),
            self.enfileirar_job(
                projeto_id,
                "render",
                cena_id=cena_idx + 1,
                payload={"modo": "cena", "cena_idx": cena_idx, "cena_str_id": cena_str_id},
            ),
        ]
        self.atualizar_status_projeto(projeto_id, "produzindo")
        return criados

    def enfileirar_refazer_render_cena(
        self, projeto_id: int, cena_idx: int, cena_str_id: str
    ) -> dict[str, Any]:
        """Enfileira re-render apenas de uma cena e re-concatenação do vídeo final."""
        job = self.enfileirar_job(
            projeto_id,
            "render",
            cena_id=cena_idx + 1,
            payload={"modo": "cena", "cena_idx": cena_idx, "cena_str_id": cena_str_id},
        )
        self.atualizar_status_projeto(projeto_id, "produzindo")
        return job

    def enfileirar_ilustracoes(
        self,
        projeto_id: int,
        *,
        versao: int | None = None,
        cena_idx: int | None = None,
        forcar: bool = False,
        so_fundo: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"forcar": bool(forcar), "so_fundo": bool(so_fundo)}
        if versao is not None:
            payload["versao"] = int(versao)
        if cena_idx is not None:
            payload["cena_idx"] = int(cena_idx)
        return self.enfileirar_job(
            projeto_id,
            "ilustracoes",
            cena_id=(cena_idx + 1) if cena_idx is not None else None,
            payload=payload,
        )

    def enfileirar_capa(self, projeto_id: int) -> dict[str, Any]:
        job = self.enfileirar_job(projeto_id, "capa", payload={"quantidade": 3})
        self.atualizar_status_projeto(projeto_id, "produzindo")
        return job

    def enfileirar_publicacao(self, projeto_id: int) -> list[dict[str, Any]]:
        criados = [
            self.enfileirar_job(projeto_id, "capa", payload={"quantidade": 3}),
            self.enfileirar_job(projeto_id, "publicacao", payload={"gerar_pacote": True}),
        ]
        self.atualizar_status_projeto(projeto_id, "produzindo")
        return criados

    def tem_jobs_pendentes(self, projeto_id: int) -> bool:
        with self.session() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM jobs
                WHERE projeto_id = ?
                  AND status IN ('na_fila', 'em_andamento', 'aguardando_omniroute', 'aguardando_janela')
                LIMIT 1
                """,
                (projeto_id,),
            ).fetchone()
            return row is not None

    def listar_jobs_projeto(self, projeto_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE projeto_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (projeto_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def recuperar_jobs_interrompidos(self) -> int:
        """Ao iniciar o worker, devolve à fila jobs que ficaram presos em 'em_andamento'."""
        with self.session(write=True) as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'na_fila',
                    started_at = NULL,
                    erro_mensagem = 'Reiniciado automaticamente após queda do worker'
                WHERE status = 'em_andamento'
                """
            )
            return cur.rowcount

    def pegar_proximo_job(self) -> dict[str, Any] | None:
        """Reivindica atomicamente o próximo job pronto para execução (1 vídeo por vez)."""
        now = utc_now_iso()
        with self.session(write=True) as conn:
            # Garante que nunca existam dois jobs em andamento simultaneamente
            ativo = conn.execute(
                "SELECT id FROM jobs WHERE status = 'em_andamento' LIMIT 1"
            ).fetchone()
            if ativo:
                return None

            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'na_fila'
                   OR (status IN ('aguardando_omniroute', 'aguardando_janela')
                       AND (proximo_retry_em IS NULL OR proximo_retry_em <= ?))
                ORDER BY created_at ASC, id ASC
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if not row:
                return None

            conn.execute(
                """
                UPDATE jobs
                SET status = 'em_andamento',
                    started_at = ?,
                    tentativas = tentativas + 1,
                    proximo_retry_em = NULL
                WHERE id = ?
                """,
                (now, row["id"]),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
            return dict(updated)

    def marcar_job_aguardando_omniroute(self, job_id: int, retry_seconds: int = 600) -> None:
        proximo = utc_after_seconds_iso(retry_seconds)
        with self.session(write=True) as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'aguardando_omniroute',
                    proximo_retry_em = ?,
                    erro_mensagem = 'OmniRoute indisponível; nova tentativa agendada automaticamente.'
                WHERE id = ?
                """,
                (proximo, job_id),
            )

    def marcar_job_aguardando_janela(self, job_id: int, retry_seconds: int = 300) -> None:
        proximo = utc_after_seconds_iso(retry_seconds)
        with self.session(write=True) as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'aguardando_janela',
                    proximo_retry_em = ?,
                    erro_mensagem = 'Fora da janela horária configurada para render.'
                WHERE id = ?
                """,
                (proximo, job_id),
            )

    def concluir_job(self, job_id: int, duracao_ms: int) -> None:
        with self.session(write=True) as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'concluido',
                    duracao_ms = ?,
                    erro_mensagem = NULL,
                    finished_at = ?
                WHERE id = ?
                """,
                (duracao_ms, utc_now_iso(), job_id),
            )

    def falhar_job(self, job_id: int, erro: str, duracao_ms: int | None = None) -> None:
        with self.session(write=True) as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'erro',
                    erro_mensagem = ?,
                    duracao_ms = ?,
                    finished_at = ?
                WHERE id = ?
                """,
                (erro[:1000], duracao_ms, utc_now_iso(), job_id),
            )

    def reenfileirar_job(self, job_id: int) -> bool:
        with self.session(write=True) as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'na_fila',
                    erro_mensagem = NULL,
                    proximo_retry_em = NULL,
                    started_at = NULL,
                    finished_at = NULL
                WHERE id = ? AND status IN ('erro', 'aguardando_omniroute', 'aguardando_janela')
                """,
                (job_id,),
            )
            if cur.rowcount > 0:
                now = utc_now_iso()
                conn.execute(
                    """
                    UPDATE projetos SET status = 'gerando_roteiro', updated_at = ?
                    WHERE status = 'erro'
                      AND id = (SELECT projeto_id FROM jobs WHERE id = ? AND tipo = 'roteiro')
                    """,
                    (now, job_id),
                )
                conn.execute(
                    """
                    UPDATE projetos SET status = 'produzindo', updated_at = ?
                    WHERE status = 'erro'
                      AND id = (SELECT projeto_id FROM jobs WHERE id = ? AND tipo IN ('narracao', 'transcricao', 'render', 'capa', 'publicacao'))
                    """,
                    (now, job_id),
                )
            return cur.rowcount > 0

    # --- Logs do OmniRoute ---

    def registrar_log_omniroute(
        self,
        tarefa: str,
        modelo: str,
        endpoint: str,
        sucesso: bool,
        duracao_ms: int,
        erro_mensagem: str | None = None,
        projeto_id: int | None = None,
    ) -> None:
        with self.session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO omniroute_logs
                    (projeto_id, tarefa, modelo, endpoint, sucesso, duracao_ms, erro_mensagem, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    projeto_id,
                    tarefa,
                    modelo,
                    endpoint,
                    1 if sucesso else 0,
                    duracao_ms,
                    (erro_mensagem or "")[:500] or None,
                    utc_now_iso(),
                ),
            )

    def listar_logs_omniroute(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                "SELECT * FROM omniroute_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Configurações editáveis no painel ---

    def obter_configuracoes(self, settings: Settings) -> dict[str, str]:
        defaults = {
            "modelo_roteiro": settings.modelo_roteiro,
            "modelo_tts": settings.modelo_tts,
            "voz_pipoca": settings.voz_pipoca,
            "modelo_transcricao": settings.modelo_transcricao,
            "modelo_imagem": settings.modelo_imagem,
            "modelo_imagem_fundo": settings.modelo_imagem_fundo,
            "trilha_padrao": settings.trilha_padrao,
            "render_janela_inicio": settings.render_janela_inicio,
            "render_janela_fim": settings.render_janela_fim,
            "limpeza_dias": str(settings.limpeza_dias),
        }
        with self.session() as conn:
            rows = conn.execute("SELECT chave, valor FROM configuracoes").fetchall()
            for r in rows:
                if r["chave"] in defaults:
                    defaults[r["chave"]] = r["valor"]
        return defaults

    def salvar_configuracoes(self, valores: dict[str, str]) -> None:
        now = utc_now_iso()
        with self.session(write=True) as conn:
            for chave, valor in valores.items():
                if chave not in CONFIG_KEYS:
                    continue
                conn.execute(
                    """
                    INSERT INTO configuracoes (chave, valor, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, updated_at = excluded.updated_at
                    """,
                    (chave, str(valor).strip(), now),
                )

    # --- Estado do Worker (heartbeat / limpeza) ---

    def registrar_worker_state(self, chave: str, valor: str) -> None:
        now = utc_now_iso()
        with self.session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO worker_state (chave, valor, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, updated_at = excluded.updated_at
                """,
                (chave, valor, now),
            )

    def obter_worker_state(self, chave: str) -> dict[str, str] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT chave, valor, updated_at FROM worker_state WHERE chave = ?",
                (chave,),
            ).fetchone()
            return dict(row) if row else None

    def listar_projetos_para_limpeza(self, dias: int) -> list[dict[str, Any]]:
        corte = (datetime.now(timezone.utc) - timedelta(days=dias)).replace(microsecond=0).isoformat()
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT id, tema, aprovado_final_em
                FROM projetos
                WHERE aprovado_final_em IS NOT NULL
                  AND aprovado_final_em <= ?
                  AND intermediarios_limpos_em IS NULL
                """,
                (corte,),
            ).fetchall()
            return [dict(r) for r in rows]

    def marcar_intermediarios_limpos(self, projeto_id: int) -> None:
        with self.session(write=True) as conn:
            conn.execute(
                "UPDATE projetos SET intermediarios_limpos_em = ?, updated_at = ? WHERE id = ?",
                (utc_now_iso(), utc_now_iso(), projeto_id),
            )


def calcular_uso_disco_bytes(data_dir: Path) -> int:
    if not data_dir.exists():
        return 0
    total = 0
    for path in data_dir.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
            except OSError:
                continue
    return total


def formatar_tamanho(num_bytes: int) -> str:
    valor = float(num_bytes)
    for unidade in ("B", "KB", "MB", "GB", "TB"):
        if valor < 1024.0 or unidade == "TB":
            return f"{valor:.1f} {unidade}" if unidade != "B" else f"{int(valor)} B"
        valor /= 1024.0
    return f"{num_bytes} B"
