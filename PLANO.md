# Plano de Desenvolvimento — Pipoca Explica

Documento de referência para continuidade entre sessões. Contém a arquitetura, as regras do projeto e o status de cada etapa.

## Resumo do Produto

Painel web + worker em background para gerar vídeos curtos verticais (**1080×1920, 30 fps, H.264 `-preset veryfast -crf 19`, AAC**) estrelados pela mascote **Pipoca**, sempre parando para aprovação humana do roteiro antes de gastar com voz e render.

- **Identidade visual da Pipoca**: ver `assets/pipoca/Três caminhos@2x.png` e `assets/pipoca/Expressões@1x.png` antes de desenhar qualquer coisa dela.
  - Paleta: corpo amarelo `#F5C542` com borda `#C3921A`, tela `#0B0D12`, olhos e boca ciano `#3FD0E8`, bochechas `#F49AB8`, pernas `#5A6074`, LED da antena rosa.
  - Rig em camadas: corpo, braço esquerdo, braço direito, pernas, antena, rosto, chapéu/acessório.
  - Expressões: `feliz`, `explicando`, `surpresa`, `pensando`, `rindo`, `sonolenta`, `triste`, `brava` (exportáveis como bitmaps 160×120 em RGB565 para ESP32).
  - Fantasias genéricas em `assets/pipoca/fantasias/`: `bruxinha`, `cientista`, `detetive`, `pirata`, `astronauta`, `chef`.
- **IA via OmniRoute** (SDK `openai` com `OMNIROUTE_BASE_URL` via env; nunca colocar endereço real em código/docs, usar `http://seu-servidor:PORTA/v1`):
  - `/v1/chat/completions`, `/v1/audio/speech`, `/v1/audio/transcriptions`, `/v1/images/generations`.
  - O OmniRoute desliga à noite: jobs de IA aguardam em `aguardando_omniroute` (retry a cada 10 min); render não depende do OmniRoute.
- **Servidor Coolify**: Xeon, **8 GB de RAM**, acesso via Tailscale (inclusive celular).
  - `web` (`mem_limit: 256m`, porta host padrão `8085` para não conflitar com a `8000` do Coolify).
  - `worker` (sem limite de CPU, `nice -n 19`, `mem_limit = RENDER_PARALELO × 512m + 512m`, cenas em paralelo + `concat -c copy`, sem Chromium/Remotion/Redis/Celery).
- **Regras de conteúdo (prompt do roteirista)**:
  - PT-BR, linguagem de Shorts, gancho forte nos primeiros 2 s, CTA no final.
  - Nunca desenhar personagens, logos ou cenas protegidos por direito autoral; usar representações simbólicas/figurantes genéricos com nome em texto.
  - Fantasias sempre genéricas (nunca cópia de personagem específico). Sem pessoas reais desenhadas, sem violência gráfica.
  - Sinalizar fatos incertos com `"incerto": true` na cena para destaque no painel.

---

## Status das Etapas

### [x] Etapa 1 — Esqueleto & Deploy no Coolify (Concluída)

- Estrutura `src/pipoca/`, `pyproject.toml` (com `package-data` para templates/static), `.gitignore`, `.dockerignore`, `.env.example`.
- SQLite em modo WAL (`src/pipoca/db/database.py`) com projetos, versões de roteiro, jobs, logs OmniRoute, configurações e heartbeat do worker.
- Painel FastAPI + Jinja2 (`src/pipoca/web/`) responsivo para celular, login via `PAINEL_SENHA`, `/health`, indicador OmniRoute online/offline e uso de disco de `data/`.
- Worker (`src/pipoca/worker/`) com recuperação de jobs no boot, `aguardando_omniroute`, janela horária de render, limpeza automática e healthcheck.
- `Dockerfile` multi-stage (`python:3.12-slim`, `ffmpeg`, `libcairo2`, fontes locais), `docker-compose.yml` e `README.md` com guia Coolify.
- Testes em `tests/test_health_and_auth.py` e `tests/test_db_and_worker.py`.

---

### [x] Etapa 2 — Renderizador Standalone + Vídeo de Demonstração (30–45 s) (Concluída)

**Objetivo**: rodar via CLI a partir de um JSON de roteiro de exemplo (ex.: *"Por que o bebê sobreviveu à Maldição da Morte?"*), gerar quadros de pré-visualização e um vídeo demo de **30 a 45 s** para aprovação do padrão visual antes de ligar o roteirista.

- **Schema Pydantic do roteiro** (`src/pipoca/schema/roteiro.py`):
  - Campos base + `cenario`, `planos` (câmera e duração), `acoes_pipoca` (entrar, apontar, pular, segurar objeto...), `figurantes`, `objetos`, `transicao_saida`, `incerto`.
- **Rig da Pipoca** (`src/pipoca/render/pipoca_rig.py`):
  - Fiel aos PNGs de `assets/pipoca/`, 8 expressões (incluindo `triste` e `brava`), fantasias iniciais, animação com antecipação/exagero/acomodação (squash & stretch), exportação 160×120 RGB565.
- **Motor de render** (`src/pipoca/render/`):
  - `cairocffi` desenhando quadros direto no `stdin` do `ffmpeg` (sem PNG por quadro), `nice -n 19`, cenas em paralelo (`RENDER_PARALELO`) gravadas em arquivo temporário + rename atômico + `concat -c copy`.
  - Cache de camadas fixas (fundo/estrelas) e brilhos/desfoques em resolução reduzida.
  - Layout 1080×1920: Topo (y 150–450), Palco (y 450–950), Legenda (y ~1000–1150, contorno preto, destaque amarelo + pop), Pipoca (y ~1150–1900) + modo preview com zonas seguras (180 px inferiores + faixa direita).
- **Nível de acabamento obrigatório na demo**:
  - Pelo menos **3 cenários ilustrados/vetoriais** com **profundidade e parallax** (3+ camadas, partículas ambiente, luz/sombra/vinheta).
  - Planos de câmera variados (geral, close na Pipoca, close no objeto) e pelo menos **2 transições diferentes** (varredura, zoom, flash, página virando, Pipoca puxando cena).
  - Pipoca atuando (entrando andando, apontando, se assustando/pulando), **figurante genérico**, objetos ilustrados e tipografia animada (ritmo: algo muda a cada 1,5–3 s).
  - Entregar **medições reais de tempo/quadro e RAM** junto com a demo (se Cairo limitar, propor alternativa leve com base nas medições).
- **Testes**: validador Pydantic, registro de primitivas e render curto de 3 s validando duração e resolução.

---

### [x] Etapa 3 — Roteirista via OmniRoute & Fluxo de Aprovação

- Cliente OmniRoute (`src/pipoca/omniroute/client.py`) com SDK `openai`, retry com backoff, timeout e log no SQLite visível no painel.
- Roteirista (`src/pipoca/omniroute/scriptwriter.py`) com prompt de sistema contendo todas as regras de conteúdo, validação Pydantic e até 2 tentativas de correção automática enviando o erro ao modelo.
- Telas de **Nova ideia** e **Roteiro** completas no painel (cartões editáveis por cena, destaque visual para `incerto: true`, aprovar / rejeitar com comentário / gerar de novo, histórico completo de versões).
- Ligação do job `roteiro` no worker.

---

### [x] Etapa 4 — Voz, Transcrição e Sincronia (Concluída)

- TTS por cena via `/v1/audio/speech` com cache por hash do texto e botão de teste rápido de voz ("ouvir a Pipoca dizendo uma frase") nas Configurações.
- Transcrição via `/v1/audio/transcriptions` para tempos palavra por palavra + fallback por amplitude do áudio dividindo o tempo pelas palavras.
- Sincronia real da legenda palavra por palavra e da boca da Pipoca no renderizador.
- Tela de **Produção** com progresso por etapa, player de narração por cena e botões para refazer apenas uma cena (voz ou render).

---

### [x] Etapa 5 — Capas e Pacote de Publicação (Concluída)

- Integração com `/v1/images/generations` para fundos de capa, cenários ilustrados e `imagem_apoio`.
- Gerador de 2–3 opções de capa (1080×1920) com fundo + Pipoca e título desenhados por cima pelo renderizador.
- Geração de título, descrição e hashtags pelo LLM.
- Tela de **Resultado**: player do vídeo, escolha de capa, edição de título/descrição/hashtags e download (sem publicação automática).

---

### [x] Etapa 6 — Polimento e Robustez (Concluída)

- Mais primitivas (gráficos, efeitos, objetos ilustrados), mais fantasias e mais cenários/figurantes.
- Trilha sonora procedural (pads + batida leve) ou de `assets/musicas/` por tom, efeitos sonoros (`whoosh`, `impacto`, `ding`, `pop`), ducking automático na fala e normalização `loudnorm` (~-14 LUFS).
- Revisão final das zonas seguras e suíte completa de testes (incluindo render curto de 3 s conferindo duração, resolução e áudio).


---

### [x] Etapa 7 — Diretor de animação (prompt dedicado por cena)

- Novo passo `src/pipoca/omniroute/diretor.py`: uma chamada ao OmniRoute **por cena**, só para o visual (o roteirista continua cuidando da fala).
  - Gera `prompt_animacao` detalhado, 3–8 `elementos_cenario` (camadas `fundo`/`meio`/`frente`) e 3–6 `objetos` com `palavra_gatilho`, ações da Pipoca e câmera.
  - Mínimos obrigatórios (3 objetos, 3 elementos): se a resposta vier pobre ou inválida, pede correção até 2 vezes; se ainda falhar, grava o motivo em `avisos_visuais` (aparece no painel).
  - Layout normalizado: objetos presos à faixa segura do palco e afastados entre si; primeiro plano só nos cantos de baixo.
- `svg_artist.py` também desenha os elementos de cenário (`viewBox 0 0 400 400`).
- Render (`src/pipoca/render/elementos.py`): elementos rasterizados uma vez (cache) e colados com parallax por camada; camada de fundo escurecida automaticamente; objetos surgem na palavra da narração (`palavra_gatilho` + `palavras_tempo`). Custo por quadro igual ao anterior.
- O job `ilustracoes` agora roda Diretor → SVGs dos objetos → SVGs do cenário, salvando cena a cena. Editar `prompt_visual` ou `prompt_animacao` no painel faz a cena ser dirigida de novo.
- Cada cena continua sendo renderizada como um vídeo próprio e juntada com `concat -c copy` no final.

---

### [x] Etapa 8 — Fundos gerados por imagem

- Schema da `Cena` ganha `prompt_fundo`, `ambiente_id` e `fundo_img` (caminho relativo do PNG).
- O Diretor de animação também pede `ambiente_id` (slug reutilizável entre cenas no mesmo lugar) e `prompt_fundo` (só o ambiente, 40–80 palavras, PT-BR).
- Novo módulo `src/pipoca/omniroute/fundos.py`: monta o prompt final flat/vetorial 9:16, gera via `/v1/images/generations` (ex.: `http://seu-servidor:PORTA/v1`), ajusta para 1080×1920, aplica saturação/brilho/desfoque/vinheta/faixa da legenda, cacheia em `DATA_DIR/cache_fundos/` por hash(prompt+modelo) e reusa um PNG por `ambiente_id` no projeto.
- Modelo configurável: `MODELO_IMAGEM_FUNDO` no `.env` e em Configurações; se vazio, usa o mesmo modelo das capas.
- Job `ilustracoes`: depois do Diretor/SVGs, gera o fundo (ou só o fundo com `so_fundo`); OmniRoute offline → `aguardando_omniroute`; falha de geração → aviso em `avisos_visuais` sem travar o job.
- Render: com `fundo_img`, desenha a imagem (Ken Burns leve) no lugar do cenário procedural, mantém partículas suaves, pula `elementos_cenario` da camada `fundo`; sem imagem, fallback procedural.
- Painel: miniatura do fundo, `prompt_fundo` editável (invalida o PNG) e botão **Refazer fundo** por cena.
