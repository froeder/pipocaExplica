"""Aplicação FastAPI do painel web Pipoca Explica."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, get_args

from pydantic import ValidationError

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from pipoca import __version__
from pipoca.config import Settings, get_settings
from pipoca.db.database import Database, calcular_uso_disco_bytes, formatar_tamanho
from pipoca.omniroute.health import OmniRouteStatus, check_omniroute_sync
from pipoca.schema import roteiro as sch
from pipoca.schema.roteiro import Roteiro
from pipoca.web.auth import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    is_authenticated,
    verify_password,
)

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

STATUS_LABELS: dict[str, str] = {
    "rascunho": "Rascunho",
    "gerando_roteiro": "Gerando roteiro",
    "aguardando_aprovacao": "Aguardando aprovação",
    "aprovado": "Aprovado",
    "produzindo": "Produzindo",
    "concluido": "Concluído",
    "erro": "Erro",
    "na_fila": "Na fila",
    "em_andamento": "Gerando",
    "aguardando_omniroute": "Aguardando OmniRoute",
    "aguardando_janela": "Aguardando horário",
}

FANTASIAS_SUGERIDAS = [
    ("", "Automática (modelo sugere)"),
    ("bruxinha", "Bruxinha"),
    ("cientista", "Cientista"),
    ("detetive", "Detetive"),
    ("pirata", "Pirata"),
    ("astronauta", "Astronauta"),
    ("chef", "Chef"),
]

TONS_DISPONIVEIS = [
    ("curioso", "Curioso"),
    ("divertido", "Divertido"),
    ("epico", "Épico"),
    ("misterioso", "Misterioso"),
    ("educativo", "Educativo"),
]


def aplicar_edicoes(roteiro: dict[str, Any], form: dict[str, Any]) -> dict[str, Any]:
    """Aplica os campos do formulário (cartões editáveis) sobre o JSON da versão atual."""
    novo = json.loads(json.dumps(roteiro))
    for campo in ("titulo", "gancho", "cta"):
        if campo in form:
            novo[campo] = str(form[campo]).strip()
    for i, cena in enumerate(novo.get("cenas", [])):
        for campo in ("titulo_topo", "subtitulo_topo", "narracao", "cenario", "expressao"):
            chave = f"cena_{i}_{campo}"
            if chave in form:
                cena[campo] = str(form[chave]).strip()
        chave = f"cena_{i}_duracao_segundos"
        if chave in form:
            cena["duracao_segundos"] = float(str(form[chave]).replace(",", "."))
        if f"cena_{i}_presente" in form:
            cena["incerto"] = f"cena_{i}_incerto" in form
            nota = str(form.get(f"cena_{i}_nota_incerteza", "")).strip()
            cena["nota_incerteza"] = nota or None
    return novo


def _worker_status_summary(db: Database) -> dict[str, Any]:
    hb = db.obter_worker_state("heartbeat")
    if not hb:
        return {"alive": False, "last_seen": None}
    try:
        last_dt = datetime.fromisoformat(hb["updated_at"])
        age = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return {"alive": age < 90, "last_seen": hb["updated_at"], "age_seconds": int(age)}
    except ValueError:
        return {"alive": False, "last_seen": hb["updated_at"]}


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)

    app = FastAPI(title="Pipoca Explica", version=__version__)
    app.state.settings = cfg
    app.state.db = db

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["status_label"] = lambda s: STATUS_LABELS.get(s, s)
    templates.env.globals["app_version"] = __version__

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if (
            path == "/health"
            or path == "/login"
            or path.startswith("/static/")
            or is_authenticated(request, cfg)
        ):
            return await call_next(request)
        if path.startswith("/api/") or path.startswith("/partials/"):
            return JSONResponse({"detail": "Não autenticado"}, status_code=401)
        return RedirectResponse(url="/login", status_code=303)

    def _base_context(request: Request, active_nav: str = "projetos") -> dict[str, Any]:
        disk_bytes = calcular_uso_disco_bytes(cfg.data_dir)
        return {
            "request": request,
            "active_nav": active_nav,
            "auth_enabled": bool(cfg.painel_senha),
            "disk_usage": formatar_tamanho(disk_bytes),
            "worker_status": _worker_status_summary(db),
        }

    # --- Healthcheck (sem auth, usado pelo Coolify) ---

    @app.get("/health")
    async def health() -> JSONResponse:
        db_ok = db.ping()
        disk_bytes = calcular_uso_disco_bytes(cfg.data_dir)
        payload = {
            "status": "ok" if db_ok else "degraded",
            "version": __version__,
            "db": "ok" if db_ok else "error",
            "worker": _worker_status_summary(db),
            "data_dir_bytes": disk_bytes,
            "render_paralelo": cfg.render_paralelo,
        }
        return JSONResponse(payload, status_code=200 if db_ok else 503)

    # --- Autenticação ---

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request) -> HTMLResponse:
        if is_authenticated(request, cfg):
            return RedirectResponse(url="/", status_code=303)
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": None},
        )

    @app.post("/login", response_class=HTMLResponse)
    async def login_submit(request: Request, senha: str = Form("")) -> HTMLResponse:
        if verify_password(senha, cfg):
            token = create_session_token(cfg.session_secret)
            resp = RedirectResponse(url="/", status_code=303)
            resp.set_cookie(
                key=COOKIE_NAME,
                value=token,
                max_age=SESSION_TTL_SECONDS,
                httponly=True,
                samesite="lax",
            )
            return resp
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Senha incorreta. Tente novamente."},
            status_code=401,
        )

    @app.post("/logout")
    async def logout() -> RedirectResponse:
        resp = RedirectResponse(url="/login", status_code=303)
        resp.delete_cookie(COOKIE_NAME)
        return resp

    # --- Indicador OmniRoute (HTMX partial + JSON) ---

    @app.get("/partials/omniroute-status", response_class=HTMLResponse)
    async def partial_omniroute_status(request: Request) -> HTMLResponse:
        status: OmniRouteStatus = await asyncio.to_thread(check_omniroute_sync, cfg)
        return templates.TemplateResponse(
            request,
            "partials/omniroute_badge.html",
            {"omni": status},
        )

    @app.get("/api/omniroute-status")
    async def api_omniroute_status() -> JSONResponse:
        status = await asyncio.to_thread(check_omniroute_sync, cfg)
        return JSONResponse(
            {"online": status.online, "latency_ms": status.latency_ms, "detail": status.detail}
        )

    # --- Telas principais ---

    @app.get("/", response_class=HTMLResponse)
    async def projetos_list(request: Request) -> HTMLResponse:
        projetos = db.listar_projetos()
        ctx = _base_context(request, active_nav="projetos")
        ctx["projetos"] = projetos
        return templates.TemplateResponse(request, "projetos.html", ctx)

    @app.get("/projetos/novo", response_class=HTMLResponse)
    async def novo_projeto_form(request: Request) -> HTMLResponse:
        ctx = _base_context(request, active_nav="novo")
        ctx["fantasias"] = FANTASIAS_SUGERIDAS
        ctx["tons"] = TONS_DISPONIVEIS
        ctx["error"] = None
        return templates.TemplateResponse(request, "novo_projeto.html", ctx)

    @app.post("/projetos/novo", response_class=HTMLResponse)
    async def novo_projeto_submit(
        request: Request,
        tema: str = Form(""),
        tom: str = Form("curioso"),
        duracao_alvo: int = Form(45),
        fantasia: str = Form(""),
    ) -> HTMLResponse:
        tema_limpo = tema.strip()
        if len(tema_limpo) < 3:
            ctx = _base_context(request, active_nav="novo")
            ctx["fantasias"] = FANTASIAS_SUGERIDAS
            ctx["tons"] = TONS_DISPONIVEIS
            ctx["error"] = "Digite um tema com pelo menos 3 caracteres."
            return templates.TemplateResponse(request, "novo_projeto.html", ctx, status_code=400)

        duracao_valida = max(30, min(60, int(duracao_alvo)))
        projeto = db.criar_projeto(
            tema=tema_limpo,
            tom=tom,
            duracao_alvo=duracao_valida,
            fantasia=fantasia or None,
            enfileirar_roteiro=True,
        )
        return RedirectResponse(url=f"/projetos/{projeto['id']}", status_code=303)

    def _render_projeto(
        request: Request,
        projeto_id: int,
        versao: int | None = None,
        erro: str | None = None,
        status_code: int = 200,
    ) -> HTMLResponse:
        projeto = db.obter_projeto(projeto_id)
        ctx = _base_context(request, active_nav="projetos")
        if not projeto:
            return templates.TemplateResponse(request, "404.html", ctx, status_code=404)
        versoes = db.listar_versoes_roteiro(projeto_id)
        atual = db.obter_versao_roteiro(projeto_id, versao) if versoes else None
        roteiro = None
        if atual:
            try:
                roteiro = json.loads(atual["conteudo_json"])
            except ValueError:
                roteiro = None
        ctx.update(
            projeto=projeto,
            versoes=versoes,
            versao_atual=atual,
            roteiro=roteiro,
            jobs=db.listar_jobs_projeto(projeto_id),
            erro=erro,
            cenarios=list(get_args(sch.CenarioTipo)),
            expressoes=list(get_args(sch.Expressao)),
            ultima_versao=versoes[0]["versao"] if versoes else None,
        )
        return templates.TemplateResponse(request, "projeto_detalhe.html", ctx, status_code=status_code)

    @app.get("/projetos/{projeto_id}", response_class=HTMLResponse)
    async def projeto_detalhe(request: Request, projeto_id: int, versao: int | None = None) -> HTMLResponse:
        return _render_projeto(request, projeto_id, versao)

    @app.post("/projetos/{projeto_id}/roteiro/salvar", response_class=HTMLResponse)
    async def roteiro_salvar(request: Request, projeto_id: int):
        base = db.obter_versao_roteiro(projeto_id)
        if not base:
            return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)
        form = await request.form()
        try:
            conteudo = aplicar_edicoes(json.loads(base["conteudo_json"]), dict(form))
            Roteiro.model_validate(conteudo)
        except (ValidationError, ValueError) as exc:
            return _render_projeto(
                request, projeto_id, erro=f"Edição inválida: {str(exc)[:400]}", status_code=400
            )
        db.salvar_versao_roteiro(projeto_id, conteudo, origem="manual")
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.post("/projetos/{projeto_id}/roteiro/aprovar")
    async def roteiro_aprovar(projeto_id: int, versao: int = Form(...)) -> RedirectResponse:
        db.aprovar_versao_roteiro(projeto_id, versao)
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.post("/projetos/{projeto_id}/roteiro/rejeitar")
    async def roteiro_rejeitar(
        projeto_id: int, versao: int = Form(...), comentario: str = Form("")
    ) -> RedirectResponse:
        db.registrar_rejeicao(projeto_id, versao, comentario.strip() or "Refaça o roteiro com outra abordagem.")
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.post("/projetos/{projeto_id}/roteiro/regenerar")
    async def roteiro_regenerar(projeto_id: int) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            db.solicitar_novo_roteiro(projeto_id)
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.post("/jobs/{job_id}/retry")
    async def retry_job(request: Request, job_id: int) -> RedirectResponse:
        db.reenfileirar_job(job_id)
        referer = request.headers.get("referer") or "/"
        return RedirectResponse(url=referer, status_code=303)

    @app.get("/configuracoes", response_class=HTMLResponse)
    async def configuracoes_page(request: Request, saved: str | None = None) -> HTMLResponse:
        ctx = _base_context(request, active_nav="config")
        ctx["config"] = db.obter_configuracoes(cfg)
        ctx["omni_logs"] = db.listar_logs_omniroute(limit=30)
        ctx["render_paralelo"] = cfg.render_paralelo
        ctx["render_paralelo_raw"] = cfg.render_paralelo_raw
        ctx["saved"] = saved == "1"
        return templates.TemplateResponse(request, "configuracoes.html", ctx)

    @app.post("/configuracoes")
    async def configuracoes_submit(
        modelo_roteiro: str = Form(""),
        modelo_tts: str = Form(""),
        voz_pipoca: str = Form(""),
        modelo_transcricao: str = Form(""),
        modelo_imagem: str = Form(""),
        trilha_padrao: str = Form("procedural"),
        render_janela_inicio: str = Form(""),
        render_janela_fim: str = Form(""),
        limpeza_dias: str = Form("7"),
    ) -> RedirectResponse:
        try:
            dias = str(max(1, int(limpeza_dias)))
        except ValueError:
            dias = str(cfg.limpeza_dias)

        db.salvar_configuracoes(
            {
                "modelo_roteiro": modelo_roteiro or cfg.modelo_roteiro,
                "modelo_tts": modelo_tts or cfg.modelo_tts,
                "voz_pipoca": voz_pipoca or cfg.voz_pipoca,
                "modelo_transcricao": modelo_transcricao or cfg.modelo_transcricao,
                "modelo_imagem": modelo_imagem or cfg.modelo_imagem,
                "trilha_padrao": trilha_padrao or "procedural",
                "render_janela_inicio": render_janela_inicio.strip(),
                "render_janela_fim": render_janela_fim.strip(),
                "limpeza_dias": dias,
            }
        )
        return RedirectResponse(url="/configuracoes?saved=1", status_code=303)

    return app

