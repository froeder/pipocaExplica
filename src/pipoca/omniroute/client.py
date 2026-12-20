"""Cliente OmniRoute (API compatível com OpenAI) com retry, timeout e log no SQLite."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable

from pipoca.config import Settings
from pipoca.db.database import Database

logger = logging.getLogger("pipoca.omniroute")


class OmniRouteIndisponivel(RuntimeError):
    """OmniRoute offline/instável: o job deve aguardar e tentar de novo mais tarde."""


class OmniRouteErro(RuntimeError):
    """Erro definitivo devolvido pelo OmniRoute (ex.: modelo inexistente, requisição inválida)."""


def _criar_sdk(settings: Settings):
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - depende do extra [ai]
        raise OmniRouteErro("Pacote 'openai' não instalado (pip install '.[ai]').") from exc

    return OpenAI(
        base_url=settings.omniroute_base_url,
        api_key=settings.omniroute_api_key or "sem-chave",
        timeout=float(settings.omniroute_timeout),
        max_retries=0,
    )


class OmniRouteClient:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        sdk: Any | None = None,
        max_tentativas: int = 3,
        backoff_base: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self.db = db
        self._sdk = sdk
        self.max_tentativas = max(1, max_tentativas)
        self.backoff_base = backoff_base
        self._sleep = sleep

    @property
    def sdk(self):
        if self._sdk is None:
            self._sdk = _criar_sdk(self.settings)
        return self._sdk

    def _executar(
        self,
        tarefa: str,
        modelo: str,
        endpoint: str,
        projeto_id: int | None,
        chamada: Callable[[], Any],
    ) -> Any:
        import openai

        ultimo_erro = ""
        for tentativa in range(1, self.max_tentativas + 1):
            inicio = time.perf_counter()
            try:
                resultado = chamada()
            except (openai.APIConnectionError, openai.APITimeoutError, openai.InternalServerError, openai.RateLimitError) as exc:
                ultimo_erro = f"{type(exc).__name__}: {exc}"
                self._log(tarefa, modelo, endpoint, False, inicio, ultimo_erro, projeto_id)
                if tentativa < self.max_tentativas:
                    self._sleep(self.backoff_base ** tentativa)
                continue
            except openai.APIStatusError as exc:
                msg = f"HTTP {exc.status_code}: {exc}"
                self._log(tarefa, modelo, endpoint, False, inicio, msg, projeto_id)
                raise OmniRouteErro(msg) from exc
            self._log(tarefa, modelo, endpoint, True, inicio, None, projeto_id)
            return resultado
        raise OmniRouteIndisponivel(ultimo_erro or "OmniRoute indisponível")

    def _log(
        self,
        tarefa: str,
        modelo: str,
        endpoint: str,
        sucesso: bool,
        inicio: float,
        erro: str | None,
        projeto_id: int | None,
    ) -> None:
        try:
            self.db.registrar_log_omniroute(
                tarefa=tarefa,
                modelo=modelo,
                endpoint=endpoint,
                sucesso=sucesso,
                duracao_ms=int((time.perf_counter() - inicio) * 1000),
                erro_mensagem=erro,
                projeto_id=projeto_id,
            )
        except Exception:  # log nunca deve derrubar a chamada
            logger.exception("Falha ao registrar log do OmniRoute")

    def chat(
        self,
        mensagens: list[dict[str, str]],
        modelo: str,
        tarefa: str = "roteiro",
        projeto_id: int | None = None,
        temperatura: float = 0.8,
    ) -> str:
        resp = self._executar(
            tarefa,
            modelo,
            "/v1/chat/completions",
            projeto_id,
            lambda: self.sdk.chat.completions.create(
                model=modelo, messages=mensagens, temperature=temperatura
            ),
        )
        try:
            return resp.choices[0].message.content or ""
        except (AttributeError, IndexError) as exc:
            raise OmniRouteErro("Resposta do OmniRoute sem conteúdo.") from exc

    def tts(
        self,
        texto: str,
        modelo: str,
        voz: str,
        projeto_id: int | None = None,
        formato: str = "mp3",
    ) -> bytes:
        resp = self._executar(
            "narracao",
            modelo,
            "/v1/audio/speech",
            projeto_id,
            lambda: self.sdk.audio.speech.create(
                model=modelo,
                voice=voz,
                input=texto,
                response_format=formato,
            ),
        )
        if isinstance(resp, (bytes, bytearray)):
            dados = bytes(resp)
        elif hasattr(resp, "read"):
            dados = resp.read()
        elif hasattr(resp, "content"):
            dados = bytes(resp.content)
        else:
            raise OmniRouteErro("Resposta de TTS em formato inesperado.")
        if not dados:
            raise OmniRouteErro("Resposta de TTS vazia.")
        return dados

    def transcrever(
        self,
        audio_path: Path | str,
        modelo: str,
        projeto_id: int | None = None,
        idioma: str = "pt",
    ) -> dict[str, Any]:
        caminho = Path(audio_path)

        def _chamar():
            with caminho.open("rb") as f:
                return self.sdk.audio.transcriptions.create(
                    model=modelo,
                    file=f,
                    response_format="verbose_json",
                    timestamp_granularities=["word"],
                    language=idioma,
                )

        resp = self._executar(
            "transcricao",
            modelo,
            "/v1/audio/transcriptions",
            projeto_id,
            _chamar,
        )
        if isinstance(resp, dict):
            return resp
        if hasattr(resp, "model_dump"):
            return resp.model_dump()
        words_raw = getattr(resp, "words", None) or []
        words = []
        for w in words_raw:
            if isinstance(w, dict):
                words.append(w)
            else:
                words.append(
                    {
                        "word": getattr(w, "word", ""),
                        "start": getattr(w, "start", 0.0),
                        "end": getattr(w, "end", 0.0),
                    }
                )
        return {
            "text": getattr(resp, "text", "") or "",
            "words": words,
        }

    def gerar_imagens(
        self,
        prompt: str,
        modelo: str,
        projeto_id: int | None = None,
        quantidade: int = 3,
        tamanho: str = "1024x1792",
        tarefa: str = "capa",
    ) -> list[bytes]:
        """Gera imagens pela API compatível (/v1/images/generations) e devolve bytes PNG/JPEG."""
        import base64
        import httpx

        quantidade = max(1, min(quantidade, 4))
        resp = self._executar(
            tarefa,
            modelo,
            "/v1/images/generations",
            projeto_id,
            lambda: self.sdk.images.generate(
                model=modelo,
                prompt=prompt,
                n=quantidade,
                size=tamanho,
            ),
        )

        dados: list[bytes] = []
        items = resp.data if hasattr(resp, "data") else resp.get("data", []) if isinstance(resp, dict) else []
        for item in items:
            b64 = item.get("b64_json") if isinstance(item, dict) else getattr(item, "b64_json", None)
            if b64:
                dados.append(base64.b64decode(b64))
                continue

            url = item.get("url") if isinstance(item, dict) else getattr(item, "url", None)
            if url:
                try:
                    r = httpx.get(url, timeout=float(self.settings.omniroute_timeout))
                    r.raise_for_status()
                except (httpx.ConnectError, httpx.TimeoutException) as exc:
                    raise OmniRouteIndisponivel(f"Falha de conexão ao baixar imagem: {exc}") from exc
                except httpx.HTTPError as exc:
                    raise OmniRouteErro(f"Erro HTTP ao baixar imagem: {exc}") from exc
                dados.append(r.content)
        if not dados:
            raise OmniRouteErro("Resposta de geração de imagens sem dados.")
        return dados
