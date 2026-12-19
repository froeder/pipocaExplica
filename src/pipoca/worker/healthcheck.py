"""Healthcheck do container worker para Docker Compose / Coolify."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from pipoca.config import get_settings
from pipoca.db.database import Database


def main() -> int:
    settings = get_settings()
    db = Database(settings.db_path)
    if not db.ping():
        return 1
    hb = db.obter_worker_state("heartbeat")
    if not hb:
        return 1
    try:
        last_dt = datetime.fromisoformat(hb["updated_at"])
        age = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return 0 if age < 90 else 1
    except ValueError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
