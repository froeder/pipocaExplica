"""Permite executar `python -m pipoca.render`."""

from __future__ import annotations

import sys

from pipoca.render.cli import main

if __name__ == "__main__":
    sys.exit(main())
