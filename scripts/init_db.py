"""Create/upgrade the local database and mirror config/sources.toml into it.

    .venv/Scripts/python.exe scripts/init_db.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common import config, db  # noqa: E402


def main() -> int:
    config.ensure_dirs()
    conn = db.connect()
    applied = db.apply_migrations(conn)
    db.sync_sources(conn)

    print(f"database: {config.DB_PATH}")
    print(f"migrations applied this run: {applied or 'none (already up to date)'}")

    tables = [
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    print(f"tables ({len(tables)}): {', '.join(tables)}")

    idx = conn.execute(
        "SELECT count(*) AS c FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()["c"]
    trg = conn.execute("SELECT count(*) AS c FROM sqlite_master WHERE type='trigger'").fetchone()["c"]
    print(f"indexes: {idx}   triggers: {trg}")

    for row in conn.execute("SELECT source_id, access_basis, permitted_use, enabled FROM source ORDER BY source_id"):
        state = "enabled" if row["enabled"] else "disabled"
        print(f"  source {row['source_id']:18s} {row['access_basis']:18s} {row['permitted_use']:24s} {state}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
