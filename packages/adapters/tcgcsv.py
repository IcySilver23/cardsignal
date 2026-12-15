"""TCGCSV adapters: daily live snapshot and the historical archive backfill.

Source basis: TCGCSV publishes a mirror of TCGplayer's own product price payloads
and explicitly encourages storing them to disk ("How do I get permission to use
TCGCSV? You don't. Permission is implicit"). Storage is local research use only;
see docs/DATA_SOURCE_FEASIBILITY.md §6.

Archive layout (verified 2026-12-07 against prices-2024-02-08.ppmd.7z):

    {date}/{categoryId}/{groupId}/prices   -> JSON
    {"success": true, "results": [
        {"productId": 202763, "lowPrice": 0.3, "midPrice": 0.69, "highPrice": 4.99,
         "marketPrice": 0.41, "directLowPrice": null, "subTypeName": "Normal"}, ...]}

Category 3 is Pokémon. `subTypeName` is TCGplayer's printing label and is kept
verbatim, because collapsing printings is how variant prices get corrupted.
A null price field means "no value reported" and is skipped — never coerced to 0.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from packages.adapters.base import Adapter, PriceRecord, register
from packages.common import config
from packages.common.log import get_logger
from packages.common.timeutil import date_iso, today_utc

log = get_logger(__name__)

POKEMON_CATEGORY_ID = "3"
CURRENCY = "USD"
ARCHIVE_DIR = config.RAW_DIR / "tcgcsv_archive"

# TCGplayer field -> internal price_kind. Anything not listed is ignored on purpose.
PRICE_FIELD_MAP: dict[str, str] = {
    "marketPrice": "aggregate_market",
    "lowPrice": "aggregate_low",
    "midPrice": "aggregate_mid",
    "highPrice": "aggregate_high",
    "directLowPrice": "aggregate_direct_low",
}


@dataclass(frozen=True, slots=True)
class ArchiveDay:
    archive_date: str
    path: Path
    sha256: str
    bytes: int


def archive_url(day: str) -> str:
    return f"https://tcgcsv.com/archive/tcgplayer/prices-{day}.ppmd.7z"


def archive_path(day: str) -> Path:
    return ARCHIVE_DIR / f"prices-{day}.ppmd.7z"


@register
class TcgCsvArchive(Adapter):
    source_id = "tcgcsv_archive"
    access_basis = "official_download"
    permitted_use = "local_research"

    # --- fetch -------------------------------------------------------------
    def download(self, day: str, *, force: bool = False) -> ArchiveDay:
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        target = archive_path(day)
        if target.exists() and target.stat().st_size > 0 and not force:
            digest = _sha256_file(target)
            return ArchiveDay(day, target, digest, target.stat().st_size)

        tmp = target.with_suffix(".part")
        resp = self.get(archive_url(day), stream=True, timeout=180)
        written = 0
        hasher = hashlib.sha256()
        with tmp.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 16):
                if not chunk:
                    continue
                fh.write(chunk)
                hasher.update(chunk)
                written += len(chunk)
        if written == 0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"empty archive for {day}")
        tmp.replace(target)
        return ArchiveDay(day, target, hasher.hexdigest(), written)

    # --- parse -------------------------------------------------------------
    def parse_archive(self, day: ArchiveDay) -> Iterator[PriceRecord]:
        """Extract the Pokémon category subtree to scratch space, then parse it.

        py7zr 1.x removed SevenZipFile.read(); extractall is the supported path.
        A day's archive extracts to a few tens of MB, which is deleted immediately.
        """
        import shutil
        import tempfile

        import py7zr  # imported lazily so the package can be imported without it

        observed_date = day.archive_date
        observed_at = f"{observed_date}T00:00:00Z"  # archive granularity is a date
        scratch = Path(tempfile.mkdtemp(prefix=f"tcgcsv-{observed_date}-", dir=str(config.DATA_DIR)))
        try:
            # Extract only the Pokémon leaves. py7zr accepts explicit file paths in
            # targets (not directories); this is ~3.5x faster than extractall because
            # it writes 192 files instead of ~6,500.
            with py7zr.SevenZipFile(str(day.path), "r") as archive:
                prefix = f"{observed_date}/{POKEMON_CATEGORY_ID}/"
                targets = [n for n in archive.getnames() if n.startswith(prefix) and n.endswith("/prices")]
                if targets:
                    archive.extract(path=str(scratch), targets=targets)
                else:
                    log.warning("archive %s contains no Pokémon price files", observed_date)
                    return

            category_dir = scratch / observed_date / POKEMON_CATEGORY_ID
            if not category_dir.is_dir():
                log.warning("archive %s contains no Pokémon category directory", day.archive_date)
                return

            for group_dir in sorted(category_dir.iterdir()):
                prices_file = group_dir / "prices"
                if not group_dir.is_dir() or not prices_file.is_file():
                    continue
                group_id = group_dir.name
                raw = prices_file.read_text(encoding="utf-8", errors="replace")
                if not raw:
                    continue
                try:
                    doc = json.loads(raw)
                except json.JSONDecodeError:
                    log.warning("%s: unparseable payload for group %s", day.archive_date, group_id)
                    continue
                if not doc.get("success", False):
                    continue
                for row in doc.get("results") or []:
                    product_id = row.get("productId")
                    if product_id is None:
                        continue
                    printing = row.get("subTypeName")
                    for field, kind in PRICE_FIELD_MAP.items():
                        value = row.get(field)
                        if value is None:
                            continue
                        try:
                            value = float(value)
                        except (TypeError, ValueError):
                            continue
                        if value <= 0:
                            # 0.00 means "no sales to price from", not a free card.
                            continue
                        yield PriceRecord(
                            external_id=str(product_id),
                            price_kind=kind,
                            value=value,
                            currency=CURRENCY,
                            observed_date=observed_date,
                            observed_at=observed_at,
                            printing=printing,
                            source_category=group_id,
                            quality="normal",
                            quality_reason="date-granularity (daily archive)",
                        )
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def health(self) -> tuple[bool, str]:
        try:
            resp = self.get("https://tcgcsv.com/last-updated.txt", timeout=30, attempts=2)
            return True, resp.text.strip()
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)


@register
class TcgCsvLive(Adapter):
    source_id = "tcgcsv_live"
    access_basis = "official_download"
    permitted_use = "local_research"

    def groups(self) -> list[dict]:
        doc = self.get_json(f"{self.cfg.base_url}/tcgplayer/{POKEMON_CATEGORY_ID}/groups")
        return list(doc.get("results") or [])

    def parse_group(self, group_id: str | int, observed_at: str) -> Iterator[PriceRecord]:
        doc = self.get_json(f"{self.cfg.base_url}/tcgplayer/{POKEMON_CATEGORY_ID}/{group_id}/prices")
        if not doc.get("success", False):
            return
        observed_date = date_iso(today_utc())
        for row in doc.get("results") or []:
            product_id = row.get("productId")
            if product_id is None:
                continue
            printing = row.get("subTypeName")
            for field, kind in PRICE_FIELD_MAP.items():
                value = row.get(field)
                if value is None:
                    continue
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    continue
                if value <= 0:
                    continue
                yield PriceRecord(
                    external_id=str(product_id),
                    price_kind=kind,
                    value=value,
                    currency=CURRENCY,
                    observed_date=observed_date,
                    observed_at=observed_at,
                    printing=printing,
                    source_category=str(group_id),
                )

    def health(self) -> tuple[bool, str]:
        try:
            doc = self.get_json(f"{self.cfg.base_url}/tcgplayer/{POKEMON_CATEGORY_ID}/groups", attempts=2)
            return bool(doc.get("success")), f"{len(doc.get('results', []))} groups"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
