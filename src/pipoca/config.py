"""Configurações da aplicação carregadas via variáveis de ambiente."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path


def _parse_int(value: str | None, default: int, minimum: int = 0) -> int:
    if not value:
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return max(minimum, parsed)


def resolve_render_paralelo(raw: str | None) -> int:
    """Resolve RENDER_PARALELO ('auto' => max(1, cpu_count - 1))."""
    if not raw or raw.strip().lower() == "auto":
        cpus = os.cpu_count() or 2
        return max(1, cpus - 1)
    return _parse_int(raw, default=1, minimum=1)


def _load_dotenv_if_present() -> None:
    """Carrega .env na raiz do projeto apenas se a variável ainda não estiver no ambiente."""
    env_path = Path(".env")
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    assets_dir: Path
    painel_senha: str
    session_secret: str
    omniroute_base_url: str
    omniroute_api_key: str
    omniroute_timeout: int
    omniroute_health_timeout: int
    omniroute_retry_interval: int
    modelo_roteiro: str
    modelo_tts: str
    voz_pipoca: str
    modelo_transcricao: str
    modelo_imagem: str
    render_paralelo_raw: str
    render_paralelo: int
    render_janela_inicio: str
    render_janela_fim: str
    limpeza_dias: int
    trilha_padrao: str
    worker_poll_interval: int
    modelo_imagem_fundo: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "pipoca.db"

    @property
    def cache_tts_dir(self) -> Path:
        return self.data_dir / "cache_tts"

    @property
    def cache_fundos_dir(self) -> Path:
        return self.data_dir / "cache_fundos"

    def ensure_data_dirs(self) -> None:
        for sub in ("", "projetos", "cache_tts", "cache_fundos", "tmp"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    _load_dotenv_if_present()

    data_dir = Path(os.environ.get("DATA_DIR", "./data")).resolve()
    assets_dir = Path(os.environ.get("ASSETS_DIR", "./assets")).resolve()
    painel_senha = os.environ.get("PAINEL_SENHA", "")
    raw_secret = os.environ.get("SESSION_SECRET", "").strip()
    if raw_secret:
        session_secret = raw_secret
    else:
        seed = f"pipoca-explica::{painel_senha or 'dev-local'}"
        session_secret = hashlib.sha256(seed.encode("utf-8")).hexdigest()

    render_raw = os.environ.get("RENDER_PARALELO", "auto").strip() or "auto"

    return Settings(
        data_dir=data_dir,
        assets_dir=assets_dir,
        painel_senha=painel_senha,
        session_secret=session_secret,
        omniroute_base_url=os.environ.get(
            "OMNIROUTE_BASE_URL", "http://seu-servidor:PORTA/v1"
        ).rstrip("/"),
        omniroute_api_key=os.environ.get("OMNIROUTE_API_KEY", ""),
        omniroute_timeout=_parse_int(os.environ.get("OMNIROUTE_TIMEOUT"), 120, minimum=5),
        omniroute_health_timeout=_parse_int(
            os.environ.get("OMNIROUTE_HEALTH_TIMEOUT"), 5, minimum=1
        ),
        omniroute_retry_interval=_parse_int(
            os.environ.get("OMNIROUTE_RETRY_INTERVAL"), 600, minimum=10
        ),
        modelo_roteiro=os.environ.get("MODELO_ROTEIRO", "gpt-4o-mini"),
        modelo_tts=os.environ.get("MODELO_TTS", "tts-1"),
        voz_pipoca=os.environ.get("VOZ_PIPOCA", "nova"),
        modelo_transcricao=os.environ.get("MODELO_TRANSCRICAO", "whisper-1"),
        modelo_imagem=os.environ.get("MODELO_IMAGEM", "dall-e-3"),
        modelo_imagem_fundo=os.environ.get("MODELO_IMAGEM_FUNDO", "").strip(),
        render_paralelo_raw=render_raw,
        render_paralelo=resolve_render_paralelo(render_raw),
        render_janela_inicio=os.environ.get("RENDER_JANELA_INICIO", "").strip(),
        render_janela_fim=os.environ.get("RENDER_JANELA_FIM", "").strip(),
        limpeza_dias=_parse_int(os.environ.get("LIMPEZA_DIAS"), 7, minimum=1),
        trilha_padrao=os.environ.get("TRILHA_PADRAO", "procedural").strip() or "procedural",
        worker_poll_interval=_parse_int(os.environ.get("WORKER_POLL_INTERVAL"), 3, minimum=1),
    )
