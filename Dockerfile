# Stage 1: build das dependências Python num virtualenv isolado
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip && \
    pip install ".[ai,render]"

# Stage 2: imagem final enxuta (sem compiladores, sem Chromium)
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DATA_DIR=/app/data \
    ASSETS_DIR=/app/assets

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      ffmpeg \
      libcairo2 \
      libffi8 \
      fontconfig \
      ca-certificates && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY src ./src
COPY assets ./assets

# Instala fontes locais do canal (copiadas do repositório, sem download em runtime)
RUN mkdir -p /usr/local/share/fonts/pipoca && \
    find /app/assets/fontes -type f \( -iname '*.ttf' -o -iname '*.otf' \) -exec cp {} /usr/local/share/fonts/pipoca/ \; && \
    fc-cache -f && \
    mkdir -p /app/data

EXPOSE 8000

CMD ["uvicorn", "pipoca.web.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
