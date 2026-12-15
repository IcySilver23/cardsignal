"""Adapter contract and registry.

Design rules enforced here rather than by convention (docs/SYSTEM_ARCHITECTURE.md §3):

1. A source that cannot declare an access basis and a permitted use cannot be
   registered, so it can never run.
2. `fetch` touches the network, `parse` is pure. Parsing is therefore testable
   from stored blobs without network access.
3. Records are typed. A price record must carry a source timestamp, a currency
   and a price kind; the loader refuses anything else.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import ClassVar, Iterable

import requests

from packages.common import config
from packages.common.log import get_logger

log = get_logger(__name__)

USER_AGENT = "CardSignalAI/0.1 (local research tool; contact: local user)"


class AccessNotPermitted(RuntimeError):
    """Raised when a source lacks a declared, allowed access basis."""


@dataclass(frozen=True, slots=True)
class PriceRecord:
    """One observation. Never constructed without a source timestamp and currency."""

    external_id: str
    price_kind: str
    value: float
    currency: str
    observed_date: str  # YYYY-MM-DD, the source's own date bucket
    observed_at: str  # ISO8601 UTC
    printing: str | None = None
    source_category: str | None = None
    display_name: str | None = None
    quality: str = "normal"
    quality_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.observed_at.endswith("Z"):
            raise ValueError(f"observed_at must be UTC ISO8601: {self.observed_at!r}")
        if not self.observed_date or len(self.observed_date) != 10:
            raise ValueError(f"observed_date must be YYYY-MM-DD: {self.observed_date!r}")
        if self.currency not in {"USD", "EUR", "GBP", "JPY"}:
            raise ValueError(f"unsupported currency {self.currency!r}")
        if self.value < 0:
            raise ValueError("negative price")


class Adapter:
    """Base class. Subclasses declare the legal basis as class attributes."""

    source_id: ClassVar[str] = ""
    access_basis: ClassVar[str] = ""
    permitted_use: ClassVar[str] = ""

    def __init__(self, cfg: config.SourceConfig | None = None) -> None:
        if cfg is None:
            cfg = config.sources().get(self.source_id)
        if cfg is None:
            raise AccessNotPermitted(f"{self.source_id} is not declared in config/sources.toml")
        if self.access_basis not in config.ALLOWED_ACCESS_BASIS:
            raise AccessNotPermitted(f"{self.source_id}: bad access_basis {self.access_basis!r}")
        if self.permitted_use not in config.ALLOWED_PERMITTED_USE:
            raise AccessNotPermitted(f"{self.source_id}: bad permitted_use {self.permitted_use!r}")
        if cfg.access_basis != self.access_basis or cfg.permitted_use != self.permitted_use:
            raise AccessNotPermitted(
                f"{self.source_id}: adapter declares {self.access_basis}/{self.permitted_use} "
                f"but config declares {cfg.access_basis}/{cfg.permitted_use}"
            )
        self.cfg = cfg
        self._last_request = 0.0
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})

    # --- rate limiting -----------------------------------------------------
    def _throttle(self) -> None:
        interval = self.cfg.min_interval_seconds
        if interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request
        if elapsed < interval:
            time.sleep(interval - elapsed)
        self._last_request = time.monotonic()

    # --- HTTP --------------------------------------------------------------
    def get(self, url: str, *, params: dict | None = None, timeout: int = 60,
            attempts: int = 4, stream: bool = False) -> requests.Response:
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            self._throttle()
            try:
                resp = self.session.get(url, params=params, timeout=timeout, stream=stream)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {resp.status_code} from {url}")
                resp.raise_for_status()
                return resp
            except Exception as exc:  # noqa: BLE001 - retried, then surfaced
                last_exc = exc
                sleep_for = min(30.0, 1.5 ** attempt)
                log.warning("%s: attempt %d/%d failed (%s); retrying in %.1fs",
                            self.source_id, attempt, attempts, exc, sleep_for)
                time.sleep(sleep_for)
        raise RuntimeError(f"{self.source_id}: giving up on {url}") from last_exc

    def get_json(self, url: str, *, params: dict | None = None, timeout: int = 60, attempts: int = 4):
        return self.get(url, params=params, timeout=timeout, attempts=attempts).json()

    # --- contract ----------------------------------------------------------
    def health(self) -> tuple[bool, str]:
        raise NotImplementedError

    def parse(self, blob) -> Iterable[PriceRecord]:
        raise NotImplementedError


REGISTRY: dict[str, type[Adapter]] = {}


def register(cls: type[Adapter]) -> type[Adapter]:
    if not cls.source_id:
        raise AccessNotPermitted("adapter has no source_id")
    if cls.access_basis not in config.ALLOWED_ACCESS_BASIS:
        raise AccessNotPermitted(f"{cls.__name__}: access_basis must be declared")
    if cls.permitted_use not in config.ALLOWED_PERMITTED_USE:
        raise AccessNotPermitted(f"{cls.__name__}: permitted_use must be declared")
    REGISTRY[cls.source_id] = cls
    return cls


def get_adapter(source_id: str) -> Adapter:
    try:
        cls = REGISTRY[source_id]
    except KeyError as exc:
        raise AccessNotPermitted(f"no adapter registered for {source_id!r}") from exc
    return cls()
