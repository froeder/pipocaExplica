# Pipoca Explica

Gerador de Shorts explicativos animados protagonizados pela mascote **Pipoca**, projetado para rodar leve no Coolify (servidor com 8 GB de RAM), usando **OmniRoute** para IA e **SQLite em modo WAL** sem Redis/Celery.

## Arquitetura (Etapa 1)

- **`web`** (`FastAPI + Jinja2`, `mem_limit: 256m`): painel responsivo para celular, login simples por `PAINEL_SENHA`, `/health`, indicador de status do OmniRoute e uso de disco de `data/`.
- **`worker`** (`nice -n 19`, sem limite de CPU): processa um vídeo por vez a partir da fila no SQLite, recupera jobs interrompidos no boot, pausa automaticamente em **`aguardando_omniroute`** quando o OmniRoute estiver desligado à noite (nova tentativa a cada 10 min), respeita janela horária de render e limpa arquivos intermediários após X dias.
- **Volume compartilhado (`/app/data`)**: guarda `pipoca.db` (WAL), áudios, cenas, vídeos e capas.

---

## Como rodar localmente

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -e ".[dev]"
cp .env.example .env
```

Suba o painel e o worker em dois terminais:

```bash
uvicorn pipoca.web.app:create_app --factory --reload --port 8000
```

```bash
python -m pipoca.worker.runner
```

Rodar os testes:

```bash
pytest
```

---

## Cálculo de memória do `worker` (`RENDER_PARALELO`)

O worker processa **um vídeo por vez**, mas renderiza as cenas desse vídeo em paralelo (um processo por cena). O número de processos é controlado por `RENDER_PARALELO` (padrão `auto` = núcleos da CPU menos 1).

Cada processo de render usa ~500 MB de RAM. Para nunca fazer o servidor usar swap, configure `WORKER_MEM_LIMIT` seguindo a fórmula:

```text
WORKER_MEM_LIMIT = (RENDER_PARALELO × 512) + 512  (em MB)
```

| `RENDER_PARALELO` | `WORKER_MEM_LIMIT` recomendado |
| --- | --- |
| `1` | `1024m` |
| `2` | `1536m` |
| `3` | `2048m` |
| `4` | `2560m` |

---

## Como apontar para o OmniRoute

O OmniRoute é compatível com a API da OpenAI. Há duas formas de configurar `OMNIROUTE_BASE_URL` no Coolify:

1. **Pela rede interna do Docker no Coolify** (recomendado quando ambos rodam no mesmo servidor e na mesma rede Docker):
   ```env
   OMNIROUTE_BASE_URL=http://omniroute:PORTA/v1
   ```
   *(Substitua `omniroute` pelo nome do container/serviço do OmniRoute na rede do Coolify e `PORTA` pela porta interna dele.)*
2. **Pelo endereço do servidor (Tailscale / LAN)**:
   ```env
   OMNIROUTE_BASE_URL=http://seu-servidor:PORTA/v1
   ```

> **OmniRoute desligado à noite:** antes de cada etapa de IA, o worker testa a disponibilidade do OmniRoute. Se ele estiver desligado, o job fica em **Aguardando OmniRoute** (não em erro) e tenta novamente a cada 10 minutos (`OMNIROUTE_RETRY_INTERVAL=600`). Renders que já têm roteiro, voz e imagens prontos não dependem do OmniRoute.

---

## Passo a passo de deploy no Coolify

1. **Criar o recurso**: no Coolify, clique em **+ New Resource → Public/Private Repository (GitHub)** e selecione o repositório `pipocaExplica` (branch `main`).
2. **Build Pack**: escolha **Docker Compose**. O Coolify detecta automaticamente o `docker-compose.yml` na raiz com os serviços `web` e `worker`.
3. **Variáveis de ambiente**: abra a aba **Environment Variables** e preencha usando [.env.example](./.env.example) como referência:
   - `PAINEL_SENHA`: defina uma senha forte para o painel.
   - `OMNIROUTE_BASE_URL`: `http://seu-servidor:PORTA/v1` (ou o nome do serviço na rede interna do Docker).
   - `OMNIROUTE_API_KEY`: sua chave do OmniRoute.
   - `MODELO_ROTEIRO`, `MODELO_TTS`, `VOZ_PIPOCA`, `MODELO_TRANSCRICAO`, `MODELO_IMAGEM`.
   - `RENDER_PARALELO` e `WORKER_MEM_LIMIT` (conforme a tabela acima).
   - `DATA_DIR=/app/data`.
4. **Volume persistente**: na aba **Storages**, confirme que o volume `pipoca_data` está montado em `/app/data` tanto no `web` quanto no `worker`, garantindo que o banco SQLite e os vídeos sobrevivam a redeploys.
5. **Domínio / acesso**: acesse pelo endereço interno/Tailscale na porta publicada (`PORT`, padrão `8085` para não conflitar com a `8000` do Coolify) ou associe o serviço `web` (porta interna `8000`) a um domínio no Coolify.
6. **Deploy e Health Check**: clique em **Deploy**. Ao finalizar, confirme que:
   - Os dois containers (`web` e `worker`) aparecem como **Healthy** no Coolify.
   - `GET http://seu-servidor:8085/health` responde HTTP `200` com `"status": "ok"` e `"db": "ok"`.
   - O painel abre no navegador (desktop e celular), pede a senha configurada e mostra o indicador do OmniRoute no topo.
