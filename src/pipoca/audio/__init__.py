"""Módulo de voz (TTS com cache), transcrição, análise de amplitude e sincronia."""

from pipoca.audio.analise import (
    alinhar_transcricao_palavras,
    concatenar_audios_cenas,
    extrair_envelope_amplitude,
    fallback_palavras_por_amplitude,
    obter_duracao_audio,
    transcrever_ou_fallback,
)
from pipoca.audio.tts import (
    FRASE_TESTE_PADRAO,
    chave_cache_tts,
    gerar_narracao_cena,
    gerar_teste_voz,
)
from pipoca.audio.polimento import polir_audio_final

__all__ = [
    "FRASE_TESTE_PADRAO",
    "chave_cache_tts",
    "gerar_narracao_cena",
    "gerar_teste_voz",
    "obter_duracao_audio",
    "extrair_envelope_amplitude",
    "alinhar_transcricao_palavras",
    "fallback_palavras_por_amplitude",
    "transcrever_ou_fallback",
    "concatenar_audios_cenas",
    "polir_audio_final",
]
