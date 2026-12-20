"""Roteirista: gera o roteiro via LLM, valida com Pydantic e corrige automaticamente."""

from __future__ import annotations

import json
import re
from typing import get_args

from pydantic import ValidationError

from pipoca.omniroute.client import OmniRouteClient
from pipoca.schema import roteiro as sch
from pipoca.schema.roteiro import Roteiro

MAX_CORRECOES = 2


class RoteiroInvalido(RuntimeError):
    """O modelo não produziu um roteiro válido mesmo após as correções automáticas."""


def _lista(tipo) -> str:
    return ", ".join(get_args(tipo))


def montar_prompt_sistema() -> str:
    return f"""Você é o roteirista do canal "Pipoca Explica": vídeos curtos verticais (Shorts) em que a mascote Pipoca, um robozinho amarelo simpático, explica curiosidades.

REGRAS DE CONTEÚDO (obrigatórias):
- Escreva tudo em português do Brasil, com linguagem de Shorts: frases curtas, ritmo rápido, tom coloquial.
- Gancho forte nos primeiros 2 segundos (a primeira cena deve prender a atenção imediatamente).
- Termine com um CTA claro na última cena (ex.: pedir comentário, seguir, sugerir próximo tema).
- NUNCA desenhe ou descreva personagens, logos, marcas ou cenas protegidos por direito autoral. Use representações simbólicas e figurantes genéricos, citando o nome apenas em texto (campo "nome" do figurante, narração ou legendas).
- Fantasias da Pipoca são sempre genéricas ({_lista(sch.Fantasia)}); jamais cópia de personagem específico. Use "nenhuma" como "fantasia_padrao" (personagem oficial da Pipoca) a menos que o usuário peça explicitamente uma fantasia.
- Sem pessoas reais desenhadas e sem violência gráfica.
- Se um fato for incerto, controverso ou não verificado, marque a cena com "incerto": true e explique em "nota_incerteza". Nunca invente fatos com ar de certeza.
- Algo deve mudar visualmente a cada 1,5 a 3 segundos (objeto novo, plano de câmera, ação da Pipoca).
- Cada cena deve ter de 3 a 6 objetos e/ou figurantes bem posicionados (nunca cenas vazias), com labels claros e cores variadas.
- Cada cena deve ter "prompt_visual": um prompt detalhado (80 a 200 palavras, em português) descrevendo a cena como uma ilustração vertical 9:16 estilo desenho animado: cenário, iluminação, paleta de cores, posição e expressão da Pipoca, cada objeto/figurante com forma, cor e detalhes, elementos de fundo e primeiro plano, e movimento de câmera. Sem texto na imagem, sem marcas ou personagens protegidos.
- O "prompt_visual" é o PROJETO da cena: escreva-o ANTES e depois derive dele os campos "cenario", "figurantes", "objetos", "planos" de câmera e a ação/expressão da Pipoca. Em cada objeto, preencha "descricao_visual" (1 frase concreta com forma, detalhes e cores do objeto real da cena — ex.: "vulcão em erupção com lava laranja brilhante e nuvem de fumaça cinza"), porque uma etapa dedicada gerará um SVG vetorial exclusivo para cada objeto; escolha em "tipo" apenas o item mais próximo do catálogo como fallback.
- Cada cena deve ter "prompt_animacao": notas curtas de direção (30 a 80 palavras) só sobre o VISUAL: ambiente e decoração do cenário, o que entra na tela em cada palavra-chave da fala e o que a Pipoca faz. Um Diretor de animação dedicado vai expandir isso cena por cena, criando os elementos de cenário e os objetos finais.

FORMATO DE SAÍDA:
Responda APENAS com um objeto JSON válido (sem markdown, sem comentários) neste formato:
{{
  "titulo": str, "tema": str, "gancho": str, "cta": str,
  "tom": um de [{_lista(sch.Roteiro.model_fields['tom'].annotation)}],
  "fantasia_padrao": um de [{_lista(sch.Fantasia)}],
  "cenas": [
    {{
      "id": str único (snake_case), "titulo_topo": str (curto, caixa alta, até 80), "subtitulo_topo": str,
      "narracao": str (texto falado, até 600), "duracao_segundos": número entre 1 e 30,
      "prompt_visual": str detalhado (até 1500),
      "prompt_animacao": str com notas de direção visual (até 600),
      "cenario": um de [{_lista(sch.CenarioTipo)}],
      "expressao": um de [{_lista(sch.Expressao)}],
      "fantasia": null ou um de [{_lista(sch.Fantasia)}],
      "pipoca_x": 0.15 a 0.85,
      "planos": [{{"tipo": um de [{_lista(sch.PlanoTipo)}], "inicio": s, "duracao": s, "alvo_x": 0-1, "alvo_y": 0-1}}],
      "acoes_pipoca": [{{"tipo": um de [{_lista(sch.AcaoPipocaTipo)}], "inicio": s, "duracao": s, "objeto": null ou um de [{_lista(sch.ObjetoTipo)}], "expressao": null ou expressão}}],
      "figurantes": [{{"nome": str, "papel": um de [{_lista(sch.FigurantePapel)}], "x": 0.05-0.95, "y": 0.1-0.95, "escala": 0.4-2, "cor": "#RRGGBB", "inicio": s, "acao": um de [parado, proteger, lancar, recuar, acenar]}}],
      "objetos": [{{"tipo": um de [{_lista(sch.ObjetoTipo)}], "label": str curto, "descricao_visual": str detalhando o objeto para desenho SVG (até 240), "x": 0.05-0.95, "y": 0.1-0.9, "escala": 0.3-2.5, "inicio": s, "animacao": um de [{_lista(sch.AnimacaoObjeto)}], "cor": null ou "#RRGGBB"}}],
      "transicao_saida": um de [{_lista(sch.TransicaoTipo)}],
      "duracao_transicao": 0.15 a 1.2,
      "incerto": bool, "nota_incerteza": null ou str
    }}
  ]
}}
Use somente os valores listados nos campos enumerados. Varie cenários, planos de câmera e transições entre as cenas. A soma de "duracao_segundos" deve ficar próxima da duração-alvo pedida (e nunca passar de 120)."""


def montar_prompt_usuario(
    tema: str,
    tom: str,
    duracao_alvo: int,
    fantasia: str | None,
    comentario: str | None = None,
    roteiro_anterior: str | None = None,
) -> str:
    partes = [
        f"Tema: {tema}",
        f"Tom desejado: {tom}",
        f"Duração-alvo total: {duracao_alvo} segundos",
        f"Fantasia da Pipoca: {fantasia or 'nenhuma (use a Pipoca oficial padrão sem fantasia)'}",
    ]
    if comentario and roteiro_anterior:
        partes.append(
            "O roteiro anterior foi REJEITADO pelo revisor. Reescreva aplicando o comentário.\n"
            f"Comentário do revisor: {comentario}\n"
            f"Roteiro anterior:\n{roteiro_anterior}"
        )
    partes.append("Gere o roteiro completo em JSON.")
    return "\n".join(partes)


def extrair_json(texto: str) -> str:
    """Remove cercas de markdown e texto ao redor, devolvendo o objeto JSON mais externo."""
    limpo = re.sub(r"^```(?:json)?\s*|\s*```$", "", texto.strip(), flags=re.IGNORECASE)
    ini, fim = limpo.find("{"), limpo.rfind("}")
    if ini == -1 or fim <= ini:
        return limpo
    return limpo[ini : fim + 1]


def _validar(texto: str) -> Roteiro:
    return Roteiro.model_validate_json(extrair_json(texto))


def _descrever_erro(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        linhas = [
            f"- {'.'.join(str(p) for p in e['loc']) or 'raiz'}: {e['msg']}" for e in exc.errors()[:15]
        ]
        return "O JSON não passou na validação do schema:\n" + "\n".join(linhas)
    return f"O JSON é inválido ou está truncado: {exc}"


def gerar_roteiro(
    client: OmniRouteClient,
    modelo: str,
    tema: str,
    tom: str = "curioso",
    duracao_alvo: int = 45,
    fantasia: str | None = None,
    comentario: str | None = None,
    roteiro_anterior: str | None = None,
    projeto_id: int | None = None,
) -> Roteiro:
    mensagens: list[dict[str, str]] = [
        {"role": "system", "content": montar_prompt_sistema()},
        {
            "role": "user",
            "content": montar_prompt_usuario(tema, tom, duracao_alvo, fantasia, comentario, roteiro_anterior),
        },
    ]
    ultimo_erro = ""
    for tentativa in range(MAX_CORRECOES + 1):
        resposta = client.chat(mensagens, modelo, tarefa="roteiro", projeto_id=projeto_id)
        try:
            return _validar(resposta)
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            ultimo_erro = _descrever_erro(exc)
            mensagens.append({"role": "assistant", "content": resposta})
            mensagens.append(
                {
                    "role": "user",
                    "content": f"{ultimo_erro}\nCorrija e responda novamente apenas com o JSON completo e válido.",
                }
            )
    raise RoteiroInvalido(
        f"Roteiro inválido após {MAX_CORRECOES} correção(ões) automática(s). {ultimo_erro[:600]}"
    )
