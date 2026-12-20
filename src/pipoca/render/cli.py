"""CLI standalone do renderizador Pipoca Explica (Etapa 2)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pipoca.config import resolve_render_paralelo
from pipoca.render.engine import renderizar_previews, renderizar_roteiro
from pipoca.render.pipoca_rig import export_all_expressions_rgb565
from pipoca.schema.roteiro import Roteiro


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pipoca.render",
        description="Renderizador standalone de vídeos verticais 1080x1920 do Pipoca Explica.",
    )
    parser.add_argument("roteiro", type=Path, help="Caminho para o arquivo JSON do roteiro.")
    parser.add_argument(
        "--saida",
        type=Path,
        default=Path("data/tmp/demo.mp4"),
        help="Caminho do vídeo MP4 de saída (padrão: data/tmp/demo.mp4).",
    )
    parser.add_argument(
        "--previews",
        type=Path,
        default=None,
        help="Diretório opcional para salvar quadros PNG de pré-visualização por cena + zonas seguras.",
    )
    parser.add_argument(
        "--zonas-seguras",
        action="store_true",
        help="Desenha o overlay de zonas seguras em todos os quadros do vídeo.",
    )
    parser.add_argument(
        "--paralelo",
        type=str,
        default="auto",
        help="Número de cenas renderizadas em paralelo ou 'auto' (padrão: auto).",
    )
    parser.add_argument(
        "--exportar-esp32",
        type=Path,
        default=None,
        help="Diretório opcional para exportar as 8 expressões em 160x120 RGB565 (ESP32).",
    )
    parser.add_argument(
        "--metricas-json",
        type=Path,
        default=None,
        help="Salva o relatório de medições de performance em JSON.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    roteiro = Roteiro.carregar_json(args.roteiro)
    paralelo = resolve_render_paralelo(args.paralelo)

    print(
        f"[pipoca-render] Roteiro: '{roteiro.titulo}' | "
        f"{len(roteiro.cenas)} cenas | {roteiro.duracao_total:.1f}s | paralelo={paralelo}"
    )

    if args.previews is not None:
        gerados = renderizar_previews(roteiro, args.previews, incluir_zonas_seguras=True)
        print(f"[pipoca-render] {len(gerados)} previews salvos em {args.previews}")

    if args.exportar_esp32 is not None:
        exp = export_all_expressions_rgb565(args.exportar_esp32)
        print(f"[pipoca-render] {len(exp)} expressões RGB565 (160x120) exportadas em {args.exportar_esp32}")

    metricas = renderizar_roteiro(
        roteiro=roteiro,
        saida_mp4=args.saida,
        paralelo=paralelo,
        mostrar_zonas_seguras=args.zonas_seguras,
    )

    mb = metricas.tamanho_bytes / (1024 * 1024)
    print(
        f"[pipoca-render] Concluído: {args.saida} ({mb:.2f} MB)\n"
        f"  Backend: {metricas.backend_cairo} | {metricas.largura}x{metricas.altura} @ {metricas.fps}fps\n"
        f"  Quadros: {metricas.total_quadros} ({metricas.duracao_video_s:.2f}s de vídeo)\n"
        f"  Tempo total: {metricas.tempo_total_s:.2f}s | "
        f"Média: {metricas.ms_por_quadro:.2f} ms/quadro ({metricas.fps_render:.1f} fps de render)\n"
        f"  Pico de RAM (worker/processo): {metricas.pico_ram_mb:.1f} MB"
    )

    if args.metricas_json is not None:
        args.metricas_json.parent.mkdir(parents=True, exist_ok=True)
        args.metricas_json.write_text(
            json.dumps(metricas.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
