"""Limpeza automática de arquivos intermediários após X dias da aprovação final."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from pipoca.db.database import Database

logger = logging.getLogger("pipoca.cleanup")

INTERMEDIATE_SUBDIRS = ("cenas", "audios", "tmp")


def limpar_intermediarios_expirados(db: Database, data_dir: Path, dias: int) -> int:
    """Remove cenas soltas e áudios intermediários de projetos aprovados há mais de `dias`."""
    projetos = db.listar_projetos_para_limpeza(dias)
    removidos = 0
    for proj in projetos:
        proj_dir = data_dir / "projetos" / str(proj["id"])
        for sub in INTERMEDIATE_SUBDIRS:
            alvo = proj_dir / sub
            if alvo.exists() and alvo.is_dir():
                shutil.rmtree(alvo, ignore_errors=True)
        db.marcar_intermediarios_limpos(int(proj["id"]))
        removidos += 1
        logger.info("Intermediários removidos do projeto #%s (%s)", proj["id"], proj["tema"])
    return removidos
