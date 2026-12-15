"""Configuration loading.

Config is TOML in config/. Environment variables override paths only.
No secrets live in this repository; credentials are read from the environment
and their absence disables the adapter rather than crashing the scheduler.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = Path(os.environ.get("CARDSIGNAL_DB", DATA_DIR / "db" / "cardsignal.db"))
LOG_DIR = DATA_DIR / "logs"
RAW_DIR = DATA_DIR / "raw"
LAKE_DIR = DATA_DIR / "lake"
MIGRATIONS_DIR = PROJECT_ROOT / "migrations"

ALLOWED_ACCESS_BASIS = {
    "official_api",
    "official_download",
    "public_rss",
    "user_export",
    "manual",
    "internal_endpoint",
    "public_web",  # a page anyone can read in a browser, with no key and no account
}
ALLOWED_PERMITTED_USE = {"local_research", "import_only", "display_with_attribution"}


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


@dataclass(frozen=True)
class SourceConfig:
    source_id: str
    name: str
    access_basis: str
    permitted_use: str
    base_url: str = ""
    rate_limit_per_min: float = 60.0
    daily_cap: int = 0
    attribution_text: str = ""
    enabled: bool = True
    requires_credential: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def min_interval_seconds(self) -> float:
        if self.rate_limit_per_min <= 0:
            return 0.0
        return 60.0 / self.rate_limit_per_min

    def credential(self) -> str | None:
        if not self.requires_credential:
            return None
        return os.environ.get(self.requires_credential)

    def is_runnable(self) -> bool:
        if not self.enabled:
            return False
        if self.requires_credential and not self.credential():
            return False
        return True

    def schedule_utc(self) -> str | None:
        return self.extra.get("schedule_utc")


def load_sources() -> dict[str, SourceConfig]:
    raw = _load_toml(CONFIG_DIR / "sources.toml")
    out: dict[str, SourceConfig] = {}
    for source_id, cfg in raw.items():
        if not isinstance(cfg, dict):
            continue
        basis = cfg.get("access_basis")
        use = cfg.get("permitted_use")
        # A source without a declared legal basis cannot exist in this system.
        if basis not in ALLOWED_ACCESS_BASIS or use not in ALLOWED_PERMITTED_USE:
            raise ValueError(
                f"source {source_id!r} has no valid access_basis/permitted_use "
                f"(got {basis!r}/{use!r})"
            )
        extra = {
            k: v
            for k, v in cfg.items()
            if k
            not in {
                "name",
                "access_basis",
                "permitted_use",
                "base_url",
                "rate_limit_per_min",
                "daily_cap",
                "attribution_text",
                "enabled",
                "requires_credential",
            }
        }
        out[source_id] = SourceConfig(
            source_id=source_id,
            name=cfg.get("name", source_id),
            access_basis=basis,
            permitted_use=use,
            base_url=cfg.get("base_url", ""),
            rate_limit_per_min=float(cfg.get("rate_limit_per_min", 60)),
            daily_cap=int(cfg.get("daily_cap", 0)),
            attribution_text=cfg.get("attribution_text", ""),
            enabled=bool(cfg.get("enabled", True)),
            requires_credential=cfg.get("requires_credential"),
            extra=extra,
        )
    return out


@lru_cache(maxsize=1)
def sources() -> dict[str, SourceConfig]:
    return load_sources()


@lru_cache(maxsize=1)
def weights() -> dict[str, Any]:
    return _load_toml(CONFIG_DIR / "weights.toml")


def ensure_dirs() -> None:
    for path in (DB_PATH.parent, LOG_DIR, RAW_DIR, LAKE_DIR):
        path.mkdir(parents=True, exist_ok=True)
