"""Cardmarket adapter — official daily price-guide download.

Basis: since June 2024 Cardmarket publishes the price guide and product catalogue
as public downloads, no key, no application (docs/DATA_SOURCE_RESEARCH.md §2.2).
The file is regenerated daily and overwritten, which is exactly why we snapshot it:
the history only exists if we keep it.

Payload shape (verified 2026-12-07):

    {"version": 1, "createdAt": "2026-12-07T01:29:50+0100",
     "priceGuides": [{"idProduct": 271439, "idCategory": 52,
                      "avg": 171.75, "low": 120, "trend": 187.12,
                      "avg1": null, "avg7": null, "avg30": null,
                      "avg-holo": null, "low-holo": null, "trend-holo": 3.93, ...}]}

Note from the live check: avg1/avg7/avg30 are null in practice, so the rolling
averages we hoped to inherit do not exist. We map whatever is populated and skip
the nulls. `low` on Cardmarket is EX+ condition, not NM — recorded in quality_reason
so nothing downstream silently treats it as a mint floor.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

from packages.adapters.base import Adapter, PriceRecord, register
from packages.common import config
from packages.common.log import get_logger
from packages.common.timeutil import date_iso, today_utc, utcnow_iso

log = get_logger(__name__)

GAME_ID = 6  # Pokémon
CURRENCY = "EUR"
RAW_DIR = config.RAW_DIR / "cardmarket"

# (field, price_kind, printing)
FIELD_MAP: tuple[tuple[str, str, str | None], ...] = (
    ("avg", "aggregate_market", None),
    ("low", "aggregate_low", None),
    ("trend", "aggregate_trend", None),
    ("avg1", "aggregate_avg_1", None),
    ("avg7", "aggregate_avg_7", None),
    ("avg30", "aggregate_avg_30", None),
    ("avg-holo", "aggregate_market", "holofoil"),
    ("low-holo", "aggregate_low", "holofoil"),
    ("trend-holo", "aggregate_trend", "holofoil"),
    ("avg1-holo", "aggregate_avg_1", "holofoil"),
    ("avg7-holo", "aggregate_avg_7", "holofoil"),
    ("avg30-holo", "aggregate_avg_30", "holofoil"),
)


@register
class CardmarketPriceGuide(Adapter):
    source_id = "cardmarket_files"
    access_basis = "official_download"
    permitted_use = "local_research"

    def price_guide_url(self) -> str:
        base = self.cfg.base_url or "https://downloads.s3.cardmarket.com/productCatalog/priceGuide"
        return f"{base}/price_guide_{GAME_ID}.json"

    def download(self) -> tuple[Path, str]:
        """Persist today's file; returns (path, createdAt from the payload)."""
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        day = date_iso(today_utc())
        target = RAW_DIR / f"price_guide_{GAME_ID}_{day}.json"
        resp = self.get(self.price_guide_url(), timeout=120)
        body = resp.content
        target.write_bytes(body)
        doc = json.loads(body)
        return target, str(doc.get("createdAt") or "")

    def parse_file(self, path: Path) -> Iterator[PriceRecord]:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        day = date_iso(today_utc())
        observed_at = utcnow_iso()
        for row in doc.get("priceGuides") or []:
            product_id = row.get("idProduct")
            if product_id is None:
                continue
            category = row.get("idCategory")
            for field, kind, printing in FIELD_MAP:
                value = row.get(field)
                if value is None:
                    continue
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    continue
                if value <= 0:
                    continue
                reason = "Cardmarket low = EX+ condition" if kind == "aggregate_low" else None
                yield PriceRecord(
                    external_id=str(product_id),
                    price_kind=kind,
                    value=value,
                    currency=CURRENCY,
                    observed_date=day,
                    observed_at=observed_at,
                    printing=printing,
                    source_category=str(category) if category is not None else None,
                    quality="normal",
                    quality_reason=reason,
                )

    def health(self) -> tuple[bool, str]:
        try:
            resp = self.get(self.price_guide_url(), timeout=60, attempts=2, stream=True)
            head = resp.raw.read(200) if hasattr(resp, "raw") else b""
            resp.close()
            return True, f"{len(head)} bytes readable"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
