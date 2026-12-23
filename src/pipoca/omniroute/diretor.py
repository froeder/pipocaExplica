"""Diretor de animação: um prompt dedicado por cena, só para cenário, objetos e movimento.

O roteirista decide O QUE é dito. O diretor recebe uma cena já escrita e decide COMO ela
aparece na tela: elementos de cenário por camada (fundo/meio/frente), 3 a 6 objetos ligados
às palavras da narração, ações da Pipoca e câmera. Os SVGs são gerados depois pelo
`svg_artist`, cena por cena, e cada cena continua sendo renderizada como um vídeo próprio.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any, get_args

from pydantic import ValidationError

from pipoca.omniroute.client import OmniRouteClient
from pipoca.schema import roteiro as sch
from pipoca.schema.roteiro import Cena

logger = logging.getLogger("pipoca.diretor")

MAX_CORRECOES = 2
MIN_OBJETOS = 2
MIN_ELEMENTOS = 1

# Faixa vertical segura dos objetos, em fração do palco (y 450..950 px):
# acima disso o objeto invade o título/subtítulo do topo.
OBJ_Y_MIN = 0.22
OBJ_Y_MAX = 0.82


def _lista(tipo: Any) -> str:
    return ", ".join(get_args(tipo))


def montar_prompt_sistema() -> str:
    return f"""Você é o DIRETOR DE ANIMAÇÃO do canal "Pipoca Explica" (Shorts verticais 1080x1920, mascote Pipoca: telinha amarela quadrada sem antena com rosto ciano, conforme assets/pipoca/pipocaOficial.png).
Você recebe UMA cena já roteirizada e cuida SÓ do visual: cenário, objetos e movimento. Não mude a narração.
PRINCÍPIO: MENOS É MAIS. O vídeo é visto no celular; cada cena deve ter UM foco claro. Prefira poucos elementos grandes e legíveis a muitos pequenos.

LAYOUT DO QUADRO (não ocupe as áreas de texto com objetos):
- Topo (y 150–450 px): título e subtítulo. Só elementos de cenário de FUNDO podem ficar atrás.
- Palco (y 450–950 px): objetos da explicação. Em "objetos", x e y são frações DO PALCO; use y entre {OBJ_Y_MIN} e {OBJ_Y_MAX}.
- Legenda (y 1000–1150 px) e Pipoca (y 1150–1900 px, no x indicado por "pipoca_x").
- Em "elementos_cenario", x e y são frações do QUADRO INTEIRO.

O QUE ENTREGAR:
1. "prompt_animacao": direção detalhada da cena (80 a 200 palavras, PT-BR): ambiente, hora do dia, iluminação, paleta, o que está no fundo, no meio e na frente, como cada objeto entra e se move e o que a Pipoca faz em cada momento da fala.
2. "cenario": o cenário base mais adequado, um de [{_lista(sch.CenarioTipo)}].
3. "elementos_cenario": de {MIN_ELEMENTOS} a 3 elementos simples que situam o ambiente (só o essencial) (ex.: estante de livros, janela com lua, vulcão ao longe, plantas, mesa com tubos de ensaio, nuvens).
   Cada um: {{"descricao_visual": 1 frase concreta com forma, detalhes e cores, "camada": "fundo"|"meio"|"frente", "x": 0-1, "y": 0-1, "escala": 0.3-4, "animacao": um de [{_lista(sch.AnimacaoElemento)}], "opacidade": 0.15-1, "espelhar": bool}}.
   - "fundo": grandes e mais escuros, longe (escala 1.5–4, opacidade 0.5–0.9), podem ficar atrás do topo.
   - "meio": dão contexto nas laterais do palco e atrás da Pipoca (escala 0.8–2).
   - "frente": no máximo 2, nos cantos de baixo (x < 0.18 ou x > 0.82, y > 0.85), para dar profundidade.
4. "objetos": de {MIN_OBJETOS} a 4 objetos que ILUSTRAM a fala, espalhados pelo palco sem se sobrepor (de preferência no máximo 3 visíveis ao mesmo tempo).
   Cada um: {{"tipo": item mais próximo do catálogo (só fallback) [{_lista(sch.ObjetoTipo)}], "label": str curto, "descricao_visual": 1 frase concreta para o SVG, "palavra_gatilho": a palavra EXATA da narração em que ele aparece, "inicio": segundos (estimativa), "x": 0.05-0.95, "y": {OBJ_Y_MIN}-{OBJ_Y_MAX}, "escala": 0.5-1.6, "animacao": um de [{_lista(sch.AnimacaoObjeto)}], "cor": null ou "#RRGGBB"}}.
   Os objetos entram em momentos diferentes, acompanhando a fala (algo novo a cada 1,5–3 s).
5. "acoes_pipoca": 2 a 4 ações [{{"tipo": um de [{_lista(sch.AcaoPipocaTipo)}], "inicio": s, "duracao": s, "objeto": null ou tipo do catálogo, "expressao": null ou um de [{_lista(sch.Expressao)}]}}], apontando para os objetos quando eles aparecem.
6. "planos": 1 a 3 planos de câmera [{{"tipo": um de [{_lista(sch.PlanoTipo)}], "inicio": s, "duracao": s, "alvo_x": 0-1, "alvo_y": 0-1}}].
7. "expressao": expressão base da Pipoca, um de [{_lista(sch.Expressao)}].
8. "ambiente_id": slug curto em minúsculas com underscore (ex.: "quarto_noite", "servidor_casa", "laboratorio"). Cenas consecutivas no MESMO lugar devem repetir exatamente o mesmo ambiente_id, para reaproveitar a imagem de fundo. Se o usuário informar o "ambiente_anterior" e a cena continuar no mesmo lugar, reuse o id dele.
9. "prompt_fundo": descrição SÓ do ambiente (40 a 80 palavras, PT-BR): lugar, hora do dia, luz, cores e no máximo 3 formas grandes e simples ao fundo, sem detalhes miúdos. NÃO mencione a Pipoca, personagens, pessoas, objetos da explicação nem texto. Se reutilizar o ambiente_id anterior, repita o prompt_fundo anterior.

REGRAS: sem texto dentro dos desenhos, sem marcas, logos, personagens protegidos ou pessoas reais, sem violência gráfica. Todos os tempos dentro da duração da cena.
10. "prompt_apoio": (opcional) descrição de 20 a 40 palavras (PT-BR) de UMA ilustração de apoio simples, com um único objeto ou metáfora central bem legível, que ilustra o conceito da cena. Sem texto, sem personagens.

Responda APENAS com um objeto JSON válido (sem markdown) com as chaves: prompt_animacao, cenario, elementos_cenario, objetos, acoes_pipoca, planos, expressao, ambiente_id, prompt_fundo, prompt_apoio."""


def montar_prompt_usuario(
    tema: str, tom: str, cena: dict[str, Any], ambiente_anterior: dict[str, str] | None = None
) -> str:
    resumo = {
        "id": cena.get("id"),
        "titulo_topo": cena.get("titulo_topo"),
        "narracao": cena.get("narracao"),
        "duracao_segundos": cena.get("duracao_segundos"),
        "cenario_atual": cena.get("cenario"),
        "pipoca_x": cena.get("pipoca_x", 0.5),
        "fantasia": cena.get("fantasia"),
        "prompt_visual": cena.get("prompt_visual"),
        "pedido_extra_de_animacao": cena.get("prompt_animacao"),
        "objetos_do_roteiro": [
            {"label": o.get("label"), "descricao_visual": o.get("descricao_visual")}
            for o in (cena.get("objetos") or [])
        ],
    }
    if ambiente_anterior:
        resumo["ambiente_anterior"] = ambiente_anterior
    return (
        f"Tema do vídeo: {tema}\nTom: {tom}\n\n"
        f"Cena:\n{json.dumps(resumo, ensure_ascii=False, indent=2)}\n\n"
        "Se houver 'pedido_extra_de_animacao', siga-o à risca e detalhe ainda mais. "
        "Gere a direção visual completa desta cena em JSON."
    )


def _extrair_json(texto: str) -> dict[str, Any]:
    s = (texto or "").strip()
    if s.startswith("```"):
        s = "\n".join(ln for ln in s.splitlines() if not ln.strip().startswith("```")).strip()
    ini, fim = s.find("{"), s.rfind("}")
    if ini >= 0 and fim > ini:
        s = s[ini : fim + 1]
    data = json.loads(s)
    if not isinstance(data, dict):
        raise ValueError("A resposta do diretor não é um objeto JSON.")
    return data


def _clamp(v: Any, lo: float, hi: float, padrao: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = padrao
    return max(lo, min(hi, f))


def _espalhar_objetos(objetos: list[dict[str, Any]]) -> None:
    """Prende os objetos na faixa segura do palco e afasta os que ficaram sobrepostos."""
    dist_min = 0.22  # em fração do palco (aprox. 1 objeto de escala 1)
    for o in objetos:
        o["x"] = _clamp(o.get("x"), 0.1, 0.9, 0.5)
        o["y"] = _clamp(o.get("y"), OBJ_Y_MIN, OBJ_Y_MAX, 0.5)
        o["escala"] = _clamp(o.get("escala"), 0.5, 1.6, 1.0)
    for _ in range(40):
        mexeu = False
        for i in range(len(objetos)):
            for j in range(i + 1, len(objetos)):
                a, b = objetos[i], objetos[j]
                # o palco é 1080x500: 1 unidade em x vale ~2,16 unidades em y
                dx = (b["x"] - a["x"]) * 2.16
                dy = b["y"] - a["y"]
                d = (dx * dx + dy * dy) ** 0.5
                alvo = dist_min * (a["escala"] + b["escala"]) / 2.0 * 2.16
                if d < alvo:
                    mexeu = True
                    if d < 1e-6:
                        dx, dy, d = 1.0, 0.0, 1.0
                    empurra = (alvo - d) / 2.0
                    ux, uy = dx / d, dy / d
                    a["x"] = _clamp(a["x"] - ux * empurra / 2.16, 0.1, 0.9, 0.5)
                    b["x"] = _clamp(b["x"] + ux * empurra / 2.16, 0.1, 0.9, 0.5)
                    a["y"] = _clamp(a["y"] - uy * empurra, OBJ_Y_MIN, OBJ_Y_MAX, 0.5)
                    b["y"] = _clamp(b["y"] + uy * empurra, OBJ_Y_MIN, OBJ_Y_MAX, 0.5)
        if not mexeu:
            break


def _ajustar_elementos(elementos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    frente = 0
    saida: list[dict[str, Any]] = []
    for el in elementos[:8]:
        camada = el.get("camada") if el.get("camada") in get_args(sch.CamadaCenario) else "meio"
        if camada == "frente":
            frente += 1
            if frente > 2:
                camada = "meio"
            else:
                # Primeiro plano só nos cantos de baixo, para não cobrir a Pipoca nem a legenda
                x = _clamp(el.get("x"), 0.0, 1.0, 0.05)
                el["x"] = min(x, 0.14) if x < 0.5 else max(x, 0.86)
                el["y"] = _clamp(el.get("y"), 0.88, 1.0, 0.94)
        el["camada"] = camada
        saida.append(el)
    return saida


def _slug(valor: Any) -> str:
    s = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:60]


def aplicar_direcao(cena: dict[str, Any], direcao: dict[str, Any]) -> dict[str, Any]:
    """Mescla a direção na cena, normaliza o layout e devolve a cena validada (dict)."""
    nova = json.loads(json.dumps(cena))
    for campo in ("prompt_animacao", "cenario", "expressao"):
        if direcao.get(campo):
            nova[campo] = direcao[campo]

    objetos = [o for o in (direcao.get("objetos") or []) if isinstance(o, dict)][:6]
    _espalhar_objetos(objetos)
    dur = float(nova.get("duracao_segundos") or 5.0)
    for o in objetos:
        o["inicio"] = _clamp(o.get("inicio"), 0.0, max(0.0, dur - 0.6), 0.0)
        o.pop("svg", None)
    nova["objetos"] = objetos

    elementos = [e for e in (direcao.get("elementos_cenario") or []) if isinstance(e, dict)]
    for e in elementos:
        e.pop("svg", None)
    nova["elementos_cenario"] = _ajustar_elementos(elementos)

    if direcao.get("acoes_pipoca"):
        nova["acoes_pipoca"] = direcao["acoes_pipoca"]
    if direcao.get("planos"):
        nova["planos"] = direcao["planos"]

    amb = _slug(direcao.get("ambiente_id"))
    pf = str(direcao.get("prompt_fundo") or "").strip()[:800]
    if amb and pf:
        if amb != nova.get("ambiente_id") or pf != (nova.get("prompt_fundo") or ""):
            nova["fundo_img"] = None  # ambiente mudou: a imagem antiga não vale mais
        nova["ambiente_id"] = amb
        nova["prompt_fundo"] = pf

    pa = str(direcao.get("prompt_apoio") or "").strip()[:600]
    if pa:
        if pa != (nova.get("prompt_apoio") or ""):
            nova["imagem_apoio"] = None
        nova["prompt_apoio"] = pa

    nova["direcao_ok"] = True
    return Cena.model_validate(nova).model_dump(mode="json")


def _checar_minimos(cena: dict[str, Any]) -> str | None:
    n_obj = len(cena.get("objetos") or [])
    n_el = len(cena.get("elementos_cenario") or [])
    faltas = []
    if n_obj < MIN_OBJETOS:
        faltas.append(f"a cena tem {n_obj} objeto(s), mas precisa de pelo menos {MIN_OBJETOS}")
    if n_el < MIN_ELEMENTOS:
        faltas.append(f"a cena tem {n_el} elemento(s) de cenário, mas precisa de pelo menos {MIN_ELEMENTOS}")
    if not (cena.get("prompt_animacao") or "").strip():
        faltas.append("falta o campo prompt_animacao")
    return "; ".join(faltas) or None


def dirigir_cena(
    client: OmniRouteClient,
    *,
    modelo: str,
    tema: str,
    tom: str,
    cena: dict[str, Any],
    projeto_id: int | None = None,
    ambiente_anterior: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Chama o OmniRoute com o prompt dedicado da cena. Devolve a cena enriquecida (dict).

    Se o modelo não cumprir os mínimos mesmo após as correções, devolve a melhor tentativa
    válida com um aviso em `avisos_visuais`; se nenhuma tentativa for válida, devolve a cena
    original com o aviso (o render segue com o que o roteiro já tinha).
    """
    mensagens: list[dict[str, str]] = [
        {"role": "system", "content": montar_prompt_sistema()},
        {"role": "user", "content": montar_prompt_usuario(tema, tom, cena, ambiente_anterior)},
    ]
    melhor: dict[str, Any] | None = None
    ultimo_erro = ""
    for _ in range(MAX_CORRECOES + 1):
        resposta = client.chat(mensagens, modelo, tarefa="direcao", projeto_id=projeto_id)
        try:
            nova = aplicar_direcao(cena, _extrair_json(resposta))
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            ultimo_erro = f"O JSON não é válido: {str(exc)[:800]}"
        else:
            falta = _checar_minimos(nova)
            if not falta:
                return nova
            melhor = nova
            ultimo_erro = f"A direção ficou pobre demais: {falta}."
        mensagens.append({"role": "assistant", "content": resposta})
        mensagens.append(
            {"role": "user", "content": f"{ultimo_erro}\nCorrija e responda de novo só com o JSON completo."}
        )

    logger.warning("Diretor não atingiu o mínimo na cena %s: %s", cena.get("id"), ultimo_erro)
    base = melhor if melhor is not None else json.loads(json.dumps(cena))
    avisos = list(base.get("avisos_visuais") or [])
    avisos.append(f"Diretor de animação: {ultimo_erro}")
    base["avisos_visuais"] = avisos
    return base


__all__ = ["aplicar_direcao", "dirigir_cena", "montar_prompt_sistema"]
