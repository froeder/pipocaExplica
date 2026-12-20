"""Aplicação FastAPI do painel web Pipoca Explica."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, get_args

from pydantic import ValidationError

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from pipoca import __version__
from pipoca.audio.tts import FRASE_TESTE_PADRAO, gerar_teste_voz
from pipoca.config import Settings, get_settings
from pipoca.db.database import Database, calcular_uso_disco_bytes, formatar_tamanho
from pipoca.omniroute.client import OmniRouteClient, OmniRouteErro, OmniRouteIndisponivel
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
from pipoca.worker.producao import (
    audio_cena_path,
    carregar_meta_cena,
    meta_cena_path,
    video_cena_path,
    video_final_path,
)
from pipoca.worker.publicacao import capa_path, gerar_metadados_publicacao, pacote_path, publicacao_dir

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
    ("nenhuma", "Nenhuma (Pipoca oficial)"),
    ("", "Automática (modelo sugere)"),
    ("bruxinha", "Bruxinha"),
    ("cientista", "Cientista"),
    ("detetive", "Detetive"),
    ("pirata", "Pirata"),
    ("astronauta", "Astronauta"),
    ("chef", "Chef"),
    ("explorador", "Explorador"),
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
        for campo in (
            "titulo_topo",
            "subtitulo_topo",
            "narracao",
            "prompt_visual",
            "prompt_animacao",
            "prompt_fundo",
            "cenario",
            "expressao",
        ):
            chave = f"cena_{i}_{campo}"
            if chave in form:
                valor = str(form[chave]).strip()
                # Mudou o que a cena mostra: o Diretor de animação precisa refazer esta cena.
                if campo in ("prompt_visual", "prompt_animacao") and valor != (cena.get(campo) or ""):
                    cena["direcao_ok"] = False
                # Mudou o ambiente: o PNG de fundo desta cena deixa de valer.
                if campo == "prompt_fundo" and valor != (cena.get("prompt_fundo") or ""):
                    cena["fundo_img"] = None
                cena[campo] = valor or None if campo == "prompt_fundo" else valor
        chave = f"cena_{i}_duracao_segundos"
        if chave in form:
            cena["duracao_segundos"] = float(str(form[chave]).replace(",", "."))
        if f"cena_{i}_presente" in form:
            cena["incerto"] = f"cena_{i}_incerto" in form
            nota = str(form.get(f"cena_{i}_nota_incerteza", "")).strip()
            cena["nota_incerteza"] = nota or None
        for j, obj in enumerate(cena.get("objetos", [])):
            k_desc = f"cena_{i}_obj_{j}_descricao_visual"
            if k_desc in form:
                obj["descricao_visual"] = str(form[k_desc]).strip()
            k_svg = f"cena_{i}_obj_{j}_svg"
            if k_svg in form:
                raw_svg = str(form[k_svg]).strip()
                if raw_svg:
                    from pipoca.render.svg_draw import validar_svg

                    obj["svg"] = validar_svg(raw_svg)
                else:
                    obj["svg"] = None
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


def create_app(
    settings: Settings | None = None,
    client_factory: Callable[[Settings, Database], OmniRouteClient] = OmniRouteClient,
) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)

    app = FastAPI(title="Pipoca Explica", version=__version__)
    app.state.settings = cfg
    app.state.db = db
    app.state.client_factory = client_factory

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

    def _job_com_problema(jobs: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Retorna o job mais recente em erro/aguardando cuja etapa ainda não foi resolvida."""
        resolvidos: set[tuple[str, Any]] = set()
        for j in jobs:
            chave = (j["tipo"], j.get("cena_id"))
            if j["status"] == "concluido":
                resolvidos.add(chave)
            elif j["status"] in ("erro", "aguardando_omniroute", "aguardando_janela") and chave not in resolvidos:
                return j
        return None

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
        jobs = db.listar_jobs_projeto(projeto_id)
        vfinal = video_final_path(cfg.data_dir, projeto_id)
        gerando_ilustracoes = any(
            j["tipo"] == "ilustracoes" and j["status"] in ("na_fila", "em_andamento", "aguardando_omniroute")
            for j in jobs
        )
        ctx.update(
            projeto=projeto,
            versoes=versoes,
            versao_atual=atual,
            versao_aprovada=db.obter_versao_aprovada(projeto_id),
            roteiro=roteiro,
            jobs=jobs,
            job_alerta=_job_com_problema(jobs),
            gerando_ilustracoes=gerando_ilustracoes,
            tem_pendentes=db.tem_jobs_pendentes(projeto_id),
            tem_video_final=vfinal.is_file() and vfinal.stat().st_size > 0,
            erro=erro,
            cenarios=list(get_args(sch.CenarioTipo)),
            expressoes=list(get_args(sch.Expressao)),
            ultima_versao=versoes[0]["versao"] if versoes else None,
        )
        return templates.TemplateResponse(request, "projeto_detalhe.html", ctx, status_code=status_code)

    @app.post("/projetos/{projeto_id}/excluir")
    async def projeto_excluir(projeto_id: int) -> RedirectResponse:
        if db.excluir_projeto(projeto_id):
            shutil.rmtree(cfg.data_dir / "projetos" / str(projeto_id), ignore_errors=True)
        return RedirectResponse(url="/", status_code=303)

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

    @app.post("/projetos/{projeto_id}/ilustracoes/gerar")
    async def ilustracoes_gerar(
        projeto_id: int, versao: int | None = Form(None), forcar: str = Form("")
    ) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            db.enfileirar_ilustracoes(projeto_id, versao=versao, forcar=bool(forcar))
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.post("/projetos/{projeto_id}/cenas/{cena_idx}/ilustracoes/gerar")
    async def cena_ilustracoes_gerar(
        projeto_id: int, cena_idx: int, versao: int | None = Form(None)
    ) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            db.enfileirar_ilustracoes(projeto_id, versao=versao, cena_idx=cena_idx, forcar=True)
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.post("/projetos/{projeto_id}/cenas/{cena_idx}/fundo/gerar")
    async def cena_fundo_gerar(
        projeto_id: int, cena_idx: int, versao: int | None = Form(None)
    ) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            db.enfileirar_ilustracoes(
                projeto_id, versao=versao, cena_idx=cena_idx, forcar=True, so_fundo=True
            )
        return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)

    @app.get("/projetos/{projeto_id}/cenas/{cena_idx}/fundo")
    async def cena_fundo_thumb(projeto_id: int, cena_idx: int, versao: int | None = None) -> Response:
        from pipoca.omniroute.fundos import resolver_caminho_fundo

        versao_row = db.obter_versao_roteiro(projeto_id, versao)
        if not versao_row:
            return Response(status_code=404)
        roteiro = json.loads(versao_row["conteudo_json"])
        cenas = roteiro.get("cenas") or []
        if not (0 <= cena_idx < len(cenas)):
            return Response(status_code=404)
        abs_path = resolver_caminho_fundo(cfg.data_dir, cenas[cena_idx].get("fundo_img"))
        if abs_path is None:
            return Response(status_code=404)
        return FileResponse(abs_path, media_type="image/png", filename=abs_path.name)

    # --- Produção (Etapa 4: voz, transcrição, sincronia e render por cena) ---

    def _ultimo_job(jobs: list[dict[str, Any]], tipo: str, cena_num: int | None = None) -> dict[str, Any] | None:
        for j in jobs:
            if j["tipo"] != tipo:
                continue
            if cena_num is not None and j.get("cena_id") != cena_num:
                continue
            return j
        return None

    def _montar_resumo_producao(projeto_id: int) -> dict[str, Any]:
        versao_aprovada = db.obter_versao_aprovada(projeto_id)
        roteiro = json.loads(versao_aprovada["conteudo_json"]) if versao_aprovada else None
        jobs = db.listar_jobs_projeto(projeto_id, limit=100)
        cenas_info: list[dict[str, Any]] = []
        narracoes_prontas = 0
        transcricoes_prontas = 0
        renders_cena_prontos = 0

        if roteiro:
            for idx, c in enumerate(roteiro.get("cenas", [])):
                cid = str(c["id"])
                ap = audio_cena_path(cfg.data_dir, projeto_id, idx, cid)
                mp = meta_cena_path(cfg.data_dir, projeto_id, idx, cid)
                vp = video_cena_path(cfg.data_dir, projeto_id, idx, cid)
                meta = carregar_meta_cena(mp)
                tem_audio = ap.is_file() and ap.stat().st_size > 0
                tem_video = vp.is_file() and vp.stat().st_size > 0
                palavras = c.get("palavras_tempo") or []
                tem_sinc = bool(palavras) or bool(meta.get("origem_sincronia"))

                if tem_audio:
                    narracoes_prontas += 1
                if tem_sinc:
                    transcricoes_prontas += 1
                if tem_video:
                    renders_cena_prontos += 1

                cenas_info.append(
                    {
                        "idx": idx,
                        "numero": idx + 1,
                        "id": cid,
                        "titulo_topo": c.get("titulo_topo", ""),
                        "narracao": c.get("narracao", ""),
                        "duracao_segundos": c.get("duracao_segundos", 0),
                        "duracao_audio_s": meta.get("duracao_audio_s"),
                        "cache_hit": meta.get("cache_hit"),
                        "origem_sincronia": meta.get("origem_sincronia"),
                        "total_palavras": len(palavras) or meta.get("total_palavras", 0),
                        "tem_audio": tem_audio,
                        "tem_video_cena": tem_video,
                        "audio_url": f"/projetos/{projeto_id}/cenas/{idx}/audio",
                        "job_narracao": _ultimo_job(jobs, "narracao", idx + 1),
                        "job_transcricao": _ultimo_job(jobs, "transcricao", idx + 1),
                        "job_render": _ultimo_job(jobs, "render", idx + 1),
                    }
                )

        total_cenas = len(cenas_info)
        vfinal = video_final_path(cfg.data_dir, projeto_id)
        tem_video_final = vfinal.is_file() and vfinal.stat().st_size > 0
        job_render_geral = _ultimo_job(jobs, "render")

        total_passos = max(1, total_cenas * 2 + 2)
        feitos = (1 if versao_aprovada else 0) + narracoes_prontas + transcricoes_prontas + (1 if tem_video_final else 0)
        progresso_pct = min(100, int(round((feitos / total_passos) * 100)))

        return {
            "versao_aprovada": versao_aprovada,
            "roteiro": roteiro,
            "cenas_info": cenas_info,
            "total_cenas": total_cenas,
            "narracoes_prontas": narracoes_prontas,
            "transcricoes_prontas": transcricoes_prontas,
            "renders_cena_prontos": renders_cena_prontos,
            "tem_video_final": tem_video_final,
            "video_url": f"/projetos/{projeto_id}/video",
            "job_render_geral": job_render_geral,
            "jobs": jobs,
            "job_alerta": _job_com_problema(jobs),
            "tem_pendentes": db.tem_jobs_pendentes(projeto_id),
            "progresso_pct": progresso_pct,
        }

    @app.get("/projetos/{projeto_id}/producao", response_class=HTMLResponse)
    async def projeto_producao(request: Request, projeto_id: int) -> HTMLResponse:
        projeto = db.obter_projeto(projeto_id)
        ctx = _base_context(request, active_nav="projetos")
        if not projeto:
            return templates.TemplateResponse(request, "404.html", ctx, status_code=404)
        ctx["projeto"] = projeto
        ctx.update(_montar_resumo_producao(projeto_id))
        return templates.TemplateResponse(request, "producao.html", ctx)

    @app.post("/projetos/{projeto_id}/producao/iniciar")
    async def producao_iniciar(projeto_id: int) -> RedirectResponse:
        versao = db.obter_versao_aprovada(projeto_id)
        if not versao:
            return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)
        roteiro = json.loads(versao["conteudo_json"])
        cenas = roteiro.get("cenas", [])
        cenas_ids = [str(c["id"]) for c in cenas]
        if cenas_ids:
            falta_svg = any(
                not c.get("direcao_ok")
                or any(not (o.get("svg") or "").strip() for o in (c.get("objetos") or []))
                or any(not (e.get("svg") or "").strip() for e in (c.get("elementos_cenario") or []))
                for c in cenas
            )
            if falta_svg:
                db.enfileirar_ilustracoes(projeto_id, versao=int(versao["versao"]), forcar=False)
            db.enfileirar_producao(projeto_id, cenas_ids)
        return RedirectResponse(url=f"/projetos/{projeto_id}/producao", status_code=303)

    @app.post("/projetos/{projeto_id}/cenas/{cena_idx}/refazer-voz")
    async def cena_refazer_voz(projeto_id: int, cena_idx: int) -> RedirectResponse:
        versao = db.obter_versao_aprovada(projeto_id)
        if not versao:
            return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)
        cenas = json.loads(versao["conteudo_json"]).get("cenas", [])
        if 0 <= cena_idx < len(cenas):
            db.enfileirar_refazer_voz_cena(projeto_id, cena_idx, str(cenas[cena_idx]["id"]))
        return RedirectResponse(url=f"/projetos/{projeto_id}/producao", status_code=303)

    @app.post("/projetos/{projeto_id}/cenas/{cena_idx}/refazer-render")
    async def cena_refazer_render(projeto_id: int, cena_idx: int) -> RedirectResponse:
        versao = db.obter_versao_aprovada(projeto_id)
        if not versao:
            return RedirectResponse(url=f"/projetos/{projeto_id}", status_code=303)
        cenas = json.loads(versao["conteudo_json"]).get("cenas", [])
        if 0 <= cena_idx < len(cenas):
            db.enfileirar_refazer_render_cena(projeto_id, cena_idx, str(cenas[cena_idx]["id"]))
        return RedirectResponse(url=f"/projetos/{projeto_id}/producao", status_code=303)

    @app.get("/projetos/{projeto_id}/cenas/{cena_idx}/audio")
    async def servir_audio_cena(projeto_id: int, cena_idx: int):
        versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
        if not versao:
            return JSONResponse({"detail": "Roteiro não encontrado"}, status_code=404)
        cenas = json.loads(versao["conteudo_json"]).get("cenas", [])
        if cena_idx < 0 or cena_idx >= len(cenas):
            return JSONResponse({"detail": "Cena não encontrada"}, status_code=404)
        ap = audio_cena_path(cfg.data_dir, projeto_id, cena_idx, str(cenas[cena_idx]["id"]))
        if not ap.is_file():
            return JSONResponse({"detail": "Áudio ainda não gerado"}, status_code=404)
        return FileResponse(ap, media_type="audio/mpeg", filename=ap.name)

    @app.get("/projetos/{projeto_id}/video")
    async def servir_video_final(projeto_id: int):
        vp = video_final_path(cfg.data_dir, projeto_id)
        if not vp.is_file():
            return JSONResponse({"detail": "Vídeo ainda não renderizado"}, status_code=404)
        return FileResponse(vp, media_type="video/mp4", filename=f"pipoca_projeto_{projeto_id}.mp4")

    @app.get("/projetos/{projeto_id}/resultado", response_class=HTMLResponse)
    async def projeto_resultado(request: Request, projeto_id: int) -> HTMLResponse:
        projeto = db.obter_projeto(projeto_id)
        if not projeto:
            return templates.TemplateResponse(request, "404.html", _base_context(request, active_nav="projetos"), status_code=404)
        versao = db.obter_versao_aprovada(projeto_id) or db.obter_versao_roteiro(projeto_id)
        roteiro = json.loads(versao["conteudo_json"]) if versao else None
        diretorio = publicacao_dir(cfg.data_dir, projeto_id)
        capas = [capa_path(cfg.data_dir, projeto_id, i) for i in range(1, 4)]
        capas_existentes = [p for p in capas if p.is_file() and p.stat().st_size > 0]
        vfinal = video_final_path(cfg.data_dir, projeto_id)
        tem_video = vfinal.is_file() and vfinal.stat().st_size > 0
        jobs = db.listar_jobs_projeto(projeto_id, limit=100)
        ctx = _base_context(request, active_nav="projetos")
        ctx.update({
            "projeto": projeto,
            "versao_aprovada": db.obter_versao_aprovada(projeto_id),
            "roteiro": roteiro,
            "tem_video": tem_video,
            "tem_video_final": tem_video,
            "video_url": f"/projetos/{projeto_id}/video",
            "capas": [
                {"numero": i + 1, "url": f"/projetos/{projeto_id}/capas/{i + 1}", "selecionada": str(p) == (projeto.get("capa_escolhida") or "")}
                for i, p in enumerate(capas)
                if p.is_file() and p.stat().st_size > 0
            ],
            "pacote_url": f"/projetos/{projeto_id}/pacote",
            "tem_pacote": pacote_path(cfg.data_dir, projeto_id).is_file(),
            "jobs": jobs,
            "job_alerta": _job_com_problema(jobs),
            "tem_pendentes": db.tem_jobs_pendentes(projeto_id),
        })
        return templates.TemplateResponse(request, "resultado.html", ctx)

    @app.post("/projetos/{projeto_id}/resultado/gerar")
    async def resultado_gerar(projeto_id: int) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            db.enfileirar_publicacao(projeto_id)
        return RedirectResponse(url=f"/projetos/{projeto_id}/resultado", status_code=303)

    @app.post("/projetos/{projeto_id}/resultado/sugerir")
    async def resultado_sugerir(projeto_id: int) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            try:
                await asyncio.to_thread(
                    gerar_metadados_publicacao, db, cfg, projeto_id, db.obter_configuracoes(cfg), app.state.client_factory
                )
            except OmniRouteIndisponivel:
                pass
        return RedirectResponse(url=f"/projetos/{projeto_id}/resultado", status_code=303)

    @app.post("/projetos/{projeto_id}/resultado/capas")
    async def resultado_regenerar_capas(projeto_id: int) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            db.enfileirar_capa(projeto_id)
        return RedirectResponse(url=f"/projetos/{projeto_id}/resultado", status_code=303)

    @app.post("/projetos/{projeto_id}/resultado/editar")
    async def resultado_editar(
        projeto_id: int,
        titulo_publicacao: str = Form(""),
        descricao_publicacao: str = Form(""),
        hashtags_publicacao: str = Form(""),
        capa_escolhida: str = Form(""),
    ) -> RedirectResponse:
        if db.obter_projeto(projeto_id):
            capa_numero = capa_escolhida.strip()
            capa = capa_path(cfg.data_dir, projeto_id, int(capa_numero)) if capa_numero.isdigit() else None
            db.atualizar_publicacao(
                projeto_id,
                titulo=titulo_publicacao.strip(),
                descricao=descricao_publicacao.strip(),
                hashtags=hashtags_publicacao.strip(),
                capa_escolhida=str(capa) if capa and capa.is_file() else None,
            )
        return RedirectResponse(url=f"/projetos/{projeto_id}/resultado", status_code=303)

    @app.get("/projetos/{projeto_id}/capas/{numero}")
    async def servir_capa(projeto_id: int, numero: int):
        if numero < 1 or numero > 3:
            return JSONResponse({"detail": "Capa inexistente"}, status_code=404)
        cp = capa_path(cfg.data_dir, projeto_id, numero)
        if not cp.is_file():
            return JSONResponse({"detail": "Capa ainda não gerada"}, status_code=404)
        return FileResponse(cp, media_type="image/png", filename=f"capa_{numero}.png")

    @app.get("/projetos/{projeto_id}/pacote")
    async def servir_pacote(projeto_id: int):
        projeto = db.obter_projeto(projeto_id)
        if not projeto:
            return JSONResponse({"detail": "Projeto não encontrado"}, status_code=404)
        destino = pacote_path(cfg.data_dir, projeto_id)
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = destino.with_suffix(".zip.tmp")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as pacote:
            vp = video_final_path(cfg.data_dir, projeto_id)
            if vp.is_file():
                pacote.write(vp, "video_final.mp4")
            for numero in range(1, 4):
                cp = capa_path(cfg.data_dir, projeto_id, numero)
                if cp.is_file():
                    pacote.write(cp, f"capa_{numero}.png")
            meta = {
                "titulo": projeto.get("titulo_publicacao") or "",
                "descricao": projeto.get("descricao_publicacao") or "",
                "hashtags": projeto.get("hashtags_publicacao") or "",
                "capa_escolhida": projeto.get("capa_escolhida") or "",
            }
            pacote.writestr("publicacao.json", json.dumps(meta, ensure_ascii=False, indent=2))
            texto_pub = "\n\n".join(p for p in (meta["titulo"], meta["descricao"], meta["hashtags"]) if p)
            pacote.writestr("publicacao.txt", texto_pub + "\n")
        os.replace(tmp_zip, destino)
        return FileResponse(destino, media_type="application/zip", filename=f"pipoca_projeto_{projeto_id}_pacote.zip")

    @app.post("/api/tts-teste")
    async def api_tts_teste(
        texto: str = Form(""),
        modelo_tts: str = Form(""),
        voz_pipoca: str = Form(""),
    ) -> Response:
        runtime_cfg = db.obter_configuracoes(cfg)
        modelo = modelo_tts.strip() or runtime_cfg.get("modelo_tts") or cfg.modelo_tts
        voz = voz_pipoca.strip() or runtime_cfg.get("voz_pipoca") or cfg.voz_pipoca
        client = app.state.client_factory(cfg, db)
        try:
            audio_bytes = await asyncio.to_thread(gerar_teste_voz, client, modelo, voz, texto)
        except OmniRouteIndisponivel as exc:
            return JSONResponse({"detail": f"OmniRoute indisponível: {exc}"}, status_code=503)
        except OmniRouteErro as exc:
            return JSONResponse({"detail": f"Erro no TTS: {exc}"}, status_code=400)
        return Response(content=audio_bytes, media_type="audio/mpeg")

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
        ctx["frase_teste_padrao"] = FRASE_TESTE_PADRAO
        return templates.TemplateResponse(request, "configuracoes.html", ctx)

    @app.post("/configuracoes")
    async def configuracoes_submit(
        modelo_roteiro: str = Form(""),
        modelo_tts: str = Form(""),
        voz_pipoca: str = Form(""),
        modelo_transcricao: str = Form(""),
        modelo_imagem: str = Form(""),
        modelo_imagem_fundo: str = Form(""),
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
                "modelo_imagem_fundo": modelo_imagem_fundo.strip(),
                "trilha_padrao": trilha_padrao or "procedural",
                "render_janela_inicio": render_janela_inicio.strip(),
                "render_janela_fim": render_janela_fim.strip(),
                "limpeza_dias": dias,
            }
        )
        return RedirectResponse(url="/configuracoes?saved=1", status_code=303)

    return app

