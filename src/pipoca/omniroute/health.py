"""Verificação leve de disponibilidade do OmniRoute (compatível com OpenAI API)."""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from pipoca.config import Settings


@dataclass(frozen=True)
class OmniRouteStatus:
    online: bool
    latency_ms: int | None
    detail: str


def check_omniroute_sync(settings: Settings) -> OmniRouteStatus:
    base_url = settings.omniroute_base_url.strip().rstrip("/")
    if not base_url or "seu-servidor" in base_url:
        return OmniRouteStatus(online=False, latency_ms=None, detail="URL não configurada")

    url = f"{base_url}/models"
    headers: dict[str, str] = {}
    if settings.omniroute_api_key:
        headers["Authorization"] = f"Bearer {settings.omniroute_api_key}"

    start = time.perf_counter()
    try:
        with httpx.Client(timeout=settings.omniroute_health_timeout) as client:
            resp = client.get(url, headers=headers)
        latency_ms = int((time.perf_counter() - start) * 1000)
        if 200 <= resp.status_code < 300:
            return OmniRouteStatus(online=True, latency_ms=latency_ms, detail="Online")
        if resp.status_code in (401, 403):
            return OmniRouteStatus(
                online=False,
                latency_ms=latency_ms,
                detail=f"Autenticação recusada (HTTP {resp.status_code})",
            )
        return OmniRouteStatus(
            online=False,
            latency_ms=latency_ms,
            detail=f"HTTP {resp.status_code}",
        )
    except httpx.TimeoutException:
        return OmniRouteStatus(online=False, latency_ms=None, detail="Timeout")
    except httpx.HTTPError as exc:
        return OmniRouteStatus(online=False, latency_ms=None, detail=f"Offline ({type(exc).__name__})")
