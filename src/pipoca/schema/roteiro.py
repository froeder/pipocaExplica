"""Schema Pydantic do roteiro do Pipoca Explica."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Expressao = Literal[
    "feliz",
    "explicando",
    "surpresa",
    "pensando",
    "rindo",
    "sonolenta",
    "triste",
    "brava",
]

Fantasia = Literal[
    "nenhuma",
    "bruxinha",
    "cientista",
    "detetive",
    "pirata",
    "astronauta",
    "chef",
    "explorador",
]

CenarioTipo = Literal[
    "noite_magica",
    "quarto_encantado",
    "biblioteca_antiga",
    "campo_energia",
    "ceu_estrelado",
    "laboratorio",
    "espaco_sideral",
]

PlanoTipo = Literal[
    "geral",
    "close_pipoca",
    "close_objeto",
    "zoom_in",
    "zoom_out",
    "pan_esquerda",
    "pan_direita",
]

AcaoPipocaTipo = Literal[
    "entrar_andando",
    "sair_andando",
    "apontar_cima",
    "apontar_esquerda",
    "apontar_direita",
    "pular",
    "assustar",
    "acenar",
    "pensar",
    "segurar_objeto",
    "comemorar",
    "puxar_cena",
]

TransicaoTipo = Literal[
    "corte",
    "varredura",
    "zoom_flash",
    "flash",
    "pagina_virando",
    "pipoca_puxa",
]

FigurantePapel = Literal[
    "mae_protetora",
    "bebe_berco",
    "figura_sombria",
    "estudioso",
    "cidadao",
    "cientista_lab",
    "explorador",
]

ObjetoTipo = Literal[
    "varinha",
    "escudo_coracao",
    "raio_energia",
    "livro_magico",
    "pergaminho",
    "coracao_brilhante",
    "estrela_brilho",
    "marca_raio",
    "balao_texto",
    "placa_numero",
    "seta",
    "lupa",
    "ampulheta",
    "escudo_runas",
    "calculadora",
    "globo",
    "grafico",
    "lampada",
    "foguete",
    "engrenagem",
    "atomo",
    "relogio",
    "cadeado",
    "chave",
    "planeta",
    "nuvem",
    "arvore",
    "casa",
    "bussola",
]

AnimacaoObjeto = Literal[
    "pop",
    "flutuar",
    "pulso",
    "deslizar_esquerda",
    "deslizar_direita",
    "raio_impacto",
    "girar",
]

CamadaCenario = Literal["fundo", "meio", "frente"]

AnimacaoElemento = Literal["parado", "flutuar", "balancar", "pulso", "piscar", "girar", "deriva"]

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class PlanoCamera(BaseModel):
    tipo: PlanoTipo = "geral"
    inicio: float = Field(0.0, ge=0.0)
    duracao: float | None = Field(default=None, gt=0.0)
    alvo_x: float = Field(0.5, ge=0.0, le=1.0)
    alvo_y: float = Field(0.5, ge=0.0, le=1.0)


class AcaoPipoca(BaseModel):
    tipo: AcaoPipocaTipo
    inicio: float = Field(0.0, ge=0.0)
    duracao: float = Field(1.5, gt=0.0)
    objeto: ObjetoTipo | None = None
    expressao: Expressao | None = None


class Figurante(BaseModel):
    nome: str = Field(..., min_length=1, max_length=40)
    papel: FigurantePapel = "cidadao"
    x: float = Field(0.5, ge=0.05, le=0.95)
    y: float = Field(0.58, ge=0.1, le=0.95)
    escala: float = Field(1.0, ge=0.4, le=2.0)
    cor: str = "#8B95B2"
    inicio: float = Field(0.0, ge=0.0)
    duracao: float | None = Field(default=None, gt=0.0)
    acao: Literal["parado", "proteger", "lancar", "recuar", "acenar"] = "parado"

    @field_validator("cor")
    @classmethod
    def _validar_cor(cls, v: str) -> str:
        if not _HEX_RE.match(v):
            raise ValueError(f"Cor inválida '{v}'; use formato hexadecimal #RRGGBB.")
        return v


class ObjetoCena(BaseModel):
    tipo: ObjetoTipo
    label: str = Field("", max_length=60)
    descricao_visual: str = Field("", max_length=240)
    svg: str | None = Field(default=None, max_length=12000)
    x: float = Field(0.5, ge=0.05, le=0.95)
    y: float = Field(0.5, ge=0.1, le=0.9)
    escala: float = Field(1.0, ge=0.3, le=2.5)
    inicio: float = Field(0.0, ge=0.0)
    duracao: float | None = Field(default=None, gt=0.0)
    animacao: AnimacaoObjeto = "pop"
    cor: str | None = None
    # Palavra da narração que faz o objeto aparecer (sincroniza com a voz no render).
    palavra_gatilho: str | None = Field(default=None, max_length=40)

    @field_validator("cor")
    @classmethod
    def _validar_cor_opcional(cls, v: str | None) -> str | None:
        if v is not None and not _HEX_RE.match(v):
            raise ValueError(f"Cor inválida '{v}'; use formato hexadecimal #RRGGBB.")
        return v

    @field_validator("svg")
    @classmethod
    def _normalizar_svg(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None


class ElementoCenario(BaseModel):
    """Decoração do cenário gerada pelo Diretor de animação (SVG por camada, com parallax)."""

    descricao_visual: str = Field(..., min_length=1, max_length=240)
    camada: CamadaCenario = "meio"
    svg: str | None = Field(default=None, max_length=12000)
    # Posição em fração do quadro inteiro (1080x1920), não do palco.
    x: float = Field(0.5, ge=0.0, le=1.0)
    y: float = Field(0.5, ge=0.0, le=1.0)
    escala: float = Field(1.0, ge=0.3, le=4.0)
    animacao: AnimacaoElemento = "parado"
    opacidade: float = Field(1.0, ge=0.15, le=1.0)
    espelhar: bool = False

    @field_validator("svg")
    @classmethod
    def _normalizar_svg(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None


class PalavraTempo(BaseModel):
    palavra: str = Field(..., min_length=1)
    inicio: float = Field(..., ge=0.0)
    fim: float = Field(..., gt=0.0)

    @model_validator(mode="after")
    def _validar_intervalo(self) -> "PalavraTempo":
        if self.fim < self.inicio:
            raise ValueError("fim da palavra deve ser maior ou igual ao inicio.")
        return self


class Cena(BaseModel):
    id: str = Field(..., min_length=1, max_length=40)
    titulo_topo: str = Field(..., min_length=1, max_length=80)
    subtitulo_topo: str = Field("", max_length=80)
    narracao: str = Field(..., min_length=1, max_length=600)
    imagem_apoio: str | None = Field(default=None, max_length=500)
    prompt_visual: str | None = Field(default=None, max_length=1500)
    # Prompt dedicado só aos detalhes de cenário, objetos e animação (usado pelo Diretor de animação).
    prompt_animacao: str | None = Field(default=None, max_length=2500)
    # Fundo gerado por imagem (Etapa 8): descrição só do ambiente, slug para reaproveitamento e PNG relativo.
    prompt_fundo: str | None = Field(default=None, max_length=800)
    prompt_apoio: str | None = Field(default=None, max_length=600)
    ambiente_id: str | None = Field(default=None, max_length=80)
    fundo_img: str | None = Field(default=None, max_length=500)
    duracao_segundos: float = Field(..., ge=1.0, le=30.0)
    cenario: CenarioTipo = "noite_magica"
    expressao: Expressao = "explicando"
    fantasia: Fantasia | None = None
    pipoca_x: float = Field(0.5, ge=0.15, le=0.85)
    planos: list[PlanoCamera] = Field(default_factory=lambda: [PlanoCamera()])
    acoes_pipoca: list[AcaoPipoca] = Field(default_factory=list)
    figurantes: list[Figurante] = Field(default_factory=list)
    objetos: list[ObjetoCena] = Field(default_factory=list)
    elementos_cenario: list[ElementoCenario] = Field(default_factory=list, max_length=14)
    direcao_ok: bool = False
    avisos_visuais: list[str] = Field(default_factory=list)
    transicao_saida: TransicaoTipo = "corte"
    duracao_transicao: float = Field(0.45, ge=0.15, le=1.2)
    incerto: bool = False
    nota_incerteza: str | None = Field(default=None, max_length=200)
    palavras_tempo: list[PalavraTempo] = Field(default_factory=list)

    @field_validator("prompt_fundo", "ambiente_id", "fundo_img")
    @classmethod
    def _normalizar_campos_fundo(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None

    @model_validator(mode="after")
    def _garantir_plano_padrao(self) -> "Cena":
        if not self.planos:
            self.planos = [PlanoCamera()]
        return self


class Roteiro(BaseModel):
    titulo: str = Field(..., min_length=1, max_length=120)
    tema: str = Field(..., min_length=1, max_length=200)
    gancho: str = Field("", max_length=200)
    cta: str = Field("", max_length=200)
    tom: Literal["curioso", "epico", "divertido", "misterioso", "educativo"] = "curioso"
    fantasia_padrao: Fantasia = "nenhuma"
    cenas: list[Cena] = Field(..., min_length=1, max_length=20)

    @model_validator(mode="after")
    def _validar_cenas(self) -> "Roteiro":
        ids = [c.id for c in self.cenas]
        if len(ids) != len(set(ids)):
            raise ValueError("Os IDs das cenas devem ser únicos.")
        if self.duracao_total > 120.0:
            raise ValueError(
                f"Duração total ({self.duracao_total:.1f}s) excede o limite de 120s para Shorts."
            )
        return self

    @property
    def duracao_total(self) -> float:
        return sum(c.duracao_segundos for c in self.cenas)

    def fantasia_da_cena(self, cena: Cena) -> Fantasia:
        return cena.fantasia if cena.fantasia is not None else self.fantasia_padrao

    @classmethod
    def carregar_json(cls, caminho: str | Path) -> "Roteiro":
        texto = Path(caminho).read_text(encoding="utf-8")
        return cls.model_validate_json(texto)
