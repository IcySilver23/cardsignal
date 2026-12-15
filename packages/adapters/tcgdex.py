"""TCGdex catalogue adapter: sets -> cards -> variants, plus the ids that bridge them.

Source basis: TCGdex publishes a free, keyless JSON API of Pokémon TCG card
metadata (`official_api`, `display_with_attribution`). It is the metadata spine
only — no price in this system comes from it; prices come from TCGCSV and
Cardmarket (docs/DATA_SOURCE_FEASIBILITY.md §4).

Verified payload shapes (2026-12-07, API v2.49.0):

    GET /v2/en/sets         -> [{id, name, logo, symbol, cardCount:{total,official}}]
    GET /v2/en/sets/{id}    -> {id, name, abbreviation:{official}, releaseDate,
                                serie:{id,name}, cardCount:{total,official,normal,holo,reverse,firstEd},
                                cards:[{id, localId, name, image}]}
    GET /v2/en/cards/{id}   -> {id, localId, name, category, rarity, illustrator, stage,
                                variants:{normal,holo,reverse,firstEdition,wPromo},
                                variants_detailed:[{type, subtype, stamp, foil,
                                                    thirdParty:{tcgplayer,cardmarket}}],
                                thirdParty:{tcgplayer, cardmarket},
                                pricing:{tcgplayer:{<printing>:{productId,...}},
                                         cardmarket:{idProduct,...}},
                                regulationMark, dexId, image, updated}

Two traps handled here, both observed live:

* the edge occasionally answers HTTP 200 with the plain-text body
  "no available server" while its origin is overloaded — parsing that as JSON is
  what a naive client does;
* 503s arrive under burst (measured: ~37% failures at 4 req/s). Every fetch is
  retried with backoff, and the import job is resumable per set so a bad window
  costs one set, not the crawl.

Card identity is ours, not TCGdex's: `pokemon:{lang}:{set}:{local}:{variant}`.
TCGdex's own card id is derivable from (set, local) and is not stored twice.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import requests

from packages.adapters.base import Adapter, register
from packages.common.log import get_logger

log = get_logger(__name__)

GAME_ID = "pokemon"

# TCGdex printing flag -> schema variant. firstEdition is handled separately
# because it selects an edition of the *finish* rather than a finish of its own.
FINISH_FLAGS: tuple[tuple[str, str], ...] = (
    ("normal", "normal"),
    ("holo", "holofoil"),
    ("reverse", "reverse_holofoil"),
)

# The id spaces a bridge row can point into. TCGCSV's archive shares TCGplayer's
# product ids, so it is covered by the tcgcsv_live rows.
MARKET_SOURCE_FOR = {"tcgplayer": "tcgcsv_live", "cardmarket": "cardmarket_files"}

IMAGE_HOST_SUFFIX = {"small": "low.webp", "large": "high.webp"}


@dataclass(frozen=True, slots=True)
class CardBrief:
    card_id: str
    local_id: str
    name: str


@dataclass(frozen=True, slots=True)
class SetRow:
    set_id: str
    lang: str
    name: str
    series: str | None
    abbreviation: str | None
    printed_total: int | None
    total: int | None
    release_date: str | None
    symbol_url: str | None
    logo_url: str | None
    cards: tuple[CardBrief, ...]


@dataclass(frozen=True, slots=True)
class CardRow:
    card_key: str
    set_id: str
    lang: str
    local_id: str
    name: str
    variant: str
    stamp: str | None
    rarity: str | None
    illustrator: str | None
    supertype: str | None
    subtypes: str | None
    pokedex: str | None
    image_url: str | None
    image_url_large: str | None
    regulation_mark: str | None


@dataclass(frozen=True, slots=True)
class ExternalId:
    """One marketplace id and the card row it belongs to.

    `card_key` is None when the payload names an id without saying which printing
    it is. Such an id is reported but kept out of the bridge: attaching it to the
    first variant row is how a 1st-edition or reverse product got mapped onto the
    plain card.
    """

    card_key: str | None
    source_id: str
    external_id: str
    printing: str | None


@dataclass(frozen=True, slots=True)
class CardEntry:
    cards: tuple[CardRow, ...]
    externals: tuple[ExternalId, ...]


def card_key(lang: str, set_id: str, local_id: str, variant: str) -> str:
    return f"{GAME_ID}:{lang}:{set_id}:{local_id}:{variant}"


def _identity(doc: dict[str, Any]) -> tuple[str, str]:
    """(set, local) as the payload states them, tolerating a payload without `set`."""
    card_id = str(doc["id"])
    set_id = str((doc.get("set") or {}).get("id") or card_id.rsplit("-", 1)[0])
    local_id = str(doc.get("localId") or card_id.rsplit("-", 1)[1])
    return set_id, local_id


# A printing label states two things: the finish, and whether it is the
# first-edition run of that finish. TCGplayer pricing keys ('reverse-holofoil'),
# TCGdex detailed types ('holo') and our own variant names ('reverse_holofoil')
# all appear in payloads, so labels are matched by token, not by equality.
FIRST_EDITION_MARKERS: tuple[str, ...] = (
    "1st-edition", "1st_edition", "1st edition", "first-edition", "firstedition",
)
GENERIC_PRINTINGS = frozenset({"card", "default", "base"})


def _label_text(*parts: Any) -> str:
    """Join parts into a matchable label: lower-case, underscores as dashes."""
    return "-".join(
        str(part).strip().lower().replace("_", "-")
        for part in parts
        if part not in (None, "", [])
    )


def _stamps(value: Any) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value if v not in (None, ""))
    return (str(value),) if value else ()


def _finish_of(label: str) -> str | None:
    if "reverse" in label:
        return "reverse_holofoil"
    # Checked before 'holo', which 'non-holo' contains.
    if "non-holo" in label or "nonholo" in label:
        return "normal"
    if "holo" in label:
        return "holofoil"
    if "normal" in label or "unlimited" in label or "plain" in label:
        return "normal"
    return None


def variant_for_printing(label: str | None, available: tuple[str, ...]) -> str | None:
    """Which of a card's variant rows one printing label names.

    None when the label names no row this card has: the id is then left out rather
    than hung on whichever row happens to be first, which is what used to put a
    1st-edition or reverse-holofoil product on the plain card.
    """
    if not available or not label:
        return None
    text = _label_text(label)
    finish = _finish_of(text)
    first = any(marker in text for marker in FIRST_EDITION_MARKERS)
    if finish is None:
        if not first:
            # 'lenticular', 'metal', ...: a printing this schema does not model.
            return "other" if "other" in available else None
        # A bare '1st Edition' carries no finish word; it is the non-holo run.
        finish = "normal"
    if first:
        finish = "first_edition_holofoil" if finish == "holofoil" else "first_edition_normal"
    return finish if finish in available else None


def printing_conflicts(label: str, variant: str) -> bool:
    """Does a marketplace printing label contradict the variant row it would hit?

    A reverse or 1st-edition product must not land on a plain row even when its id
    is the only candidate the bridge holds.
    """
    text = _label_text(label)
    if "reverse" in text and variant != "reverse_holofoil":
        return True
    first = any(marker in text for marker in FIRST_EDITION_MARKERS)
    return first and not variant.startswith("first_edition")


FINISHES = frozenset({"normal", "holofoil", "reverse_holofoil"})


def finish_of(label: str | None) -> str | None:
    """The finish one marketplace printing label names, if it names one we model.

    None for generic labels ('card', 'default') and for finishes the schema does not
    carry ('lenticular', 'metal'), so a caller can tell 'no opinion' from 'a different
    finish' instead of treating both as a mismatch.
    """
    return _finish_of(_label_text(label)) if label else None


def variant_finish(variant: str) -> str | None:
    """The finish a card row belongs to: `first_edition_holofoil` -> `holofoil`."""
    finish = variant.removeprefix("first_edition_")
    return finish if finish in FINISHES else None


def variants_for(flags: dict[str, Any]) -> tuple[str, ...]:
    """Schema variants implied by TCGdex's availability flags.

    A card flagged firstEdition was also sold unlimited in most sets, and
    TCGplayer keeps those as separate products, so both rows are emitted.
    """
    out = [variant for flag, variant in FINISH_FLAGS if flags.get(flag)]
    if flags.get("firstEdition"):
        out.append("first_edition_holofoil" if flags.get("holo") else "first_edition_normal")
    if not out:
        # Energies and some promos carry no flags at all; the card still exists.
        out.append("other")
    return tuple(out)


def parse_set(doc: dict[str, Any], lang: str = "en") -> SetRow:
    """Turn a set payload into a row. Works for both the index and the detail."""
    set_id = str(doc["id"])
    counts = doc.get("cardCount") or {}
    abbreviation = (doc.get("abbreviation") or {}).get("official")
    cards = tuple(
        CardBrief(
            card_id=str(card["id"]),
            local_id=str(card.get("localId") or ""),
            name=str(card.get("name") or ""),
        )
        for card in doc.get("cards") or []
    )
    return SetRow(
        set_id=set_id,
        lang=lang,
        name=str(doc.get("name") or set_id),
        series=(doc.get("serie") or {}).get("name"),
        abbreviation=str(abbreviation) if abbreviation else None,
        printed_total=_int(counts.get("official")),
        total=_int(counts.get("total")),
        release_date=doc.get("releaseDate"),
        symbol_url=doc.get("symbol"),
        logo_url=doc.get("logo"),
        cards=cards,
    )


def parse_card(doc: dict[str, Any], lang: str = "en") -> CardEntry:
    card_id = str(doc["id"])
    set_id, local_id = _identity(doc)
    name = str(doc.get("name") or "").strip()
    if not name:
        raise ValueError(f"tcgdex card {card_id} has no name")

    image = doc.get("image")
    image_url = f"{image}/{IMAGE_HOST_SUFFIX['small']}" if image else None
    image_large = f"{image}/{IMAGE_HOST_SUFFIX['large']}" if image else None
    stamp = doc.get("stamp")
    if isinstance(stamp, (list, tuple)):
        stamp = ",".join(str(s) for s in stamp) or None
    dex = doc.get("dexId")
    pokedex = ",".join(str(n) for n in dex) if isinstance(dex, list) and dex else None

    variants = variants_for(doc.get("variants") or {})
    rows = tuple(
        CardRow(
            card_key=card_key(lang, set_id, local_id, variant),
            set_id=set_id,
            lang=lang,
            local_id=local_id,
            name=name,
            variant=variant,
            stamp=str(stamp) if stamp else None,
            rarity=doc.get("rarity"),
            illustrator=doc.get("illustrator"),
            supertype=doc.get("category"),
            subtypes=doc.get("stage"),
            pokedex=pokedex,
            image_url=image_url,
            image_url_large=image_large,
            regulation_mark=doc.get("regulationMark"),
        )
        for variant in variants
    )
    return CardEntry(cards=rows, externals=collect_externals(doc, lang, variants))


def collect_externals(
    doc: dict[str, Any],
    lang: str = "en",
    available: tuple[str, ...] | None = None,
) -> tuple[ExternalId, ...]:
    """Every TCGplayer/Cardmarket id the payload states, on the row it belongs to.

    Three places carry them, and they are not redundant: the card-level
    `thirdParty` is the default product, `pricing.tcgplayer` is keyed by TCGplayer's
    own printing label, and `variants_detailed` gives per-printing ids including
    stamps (1st edition, pre-release, staff) that TCGplayer sells as their own
    products.

    Each id is attached to the variant row for its own printing, so a 1st-edition
    or reverse-holofoil product never lands on the plain row by default.

    TCGdex often states one product for two printings: the same TCGplayer
    `productId` appears under both `normal` and `reverse-holofoil`, and Base Set's
    shadowless and 1st-edition shadowless entries share an id. Those ids are
    returned once per claimed row, so the second printing is recorded rather than
    collapsed onto the first. `ids_shared` in the import totals counts them; the
    mapping step has to resolve them with `market_product.printing`, not guess.
    An id whose every claim names a finish this card does not carry is returned
    with `card_key=None` and kept out of the bridge.
    """
    set_id, local_id = _identity(doc)
    if available is None:
        available = variants_for(doc.get("variants") or {})

    # (source, external id) -> claims as (priority, label, resolved variant).
    # Priority only decides which label is recorded: variants_detailed knows the
    # stamp, pricing knows TCGplayer's key, the card-level id is generic.
    claims: dict[tuple[str, str], list[tuple[int, str, str | None]]] = {}

    def add(
        source: str | None,
        value: Any,
        label: str,
        priority: int,
        descriptor: str | None = None,
    ) -> None:
        if source is None or value in (None, ""):
            return
        text = descriptor if descriptor is not None else label
        if _label_text(text) in GENERIC_PRINTINGS:
            # A card-level id is the card's default product, not a printing claim.
            variant = available[0] if available else None
        else:
            variant = variant_for_printing(text, available)
        claims.setdefault((source, str(value)), []).append((priority, label, variant))

    card_level = doc.get("thirdParty") or {}
    add(MARKET_SOURCE_FOR["tcgplayer"], card_level.get("tcgplayer"), "card", 1)
    add(MARKET_SOURCE_FOR["cardmarket"], card_level.get("cardmarket"), "card", 1)

    pricing = doc.get("pricing") or {}
    for printing, payload in (pricing.get("tcgplayer") or {}).items():
        if not isinstance(payload, dict):
            continue
        add(MARKET_SOURCE_FOR["tcgplayer"], payload.get("productId"), str(printing), 2)
    cardmarket = pricing.get("cardmarket") or {}
    if isinstance(cardmarket, dict):
        add(MARKET_SOURCE_FOR["cardmarket"], cardmarket.get("idProduct"), "card", 1)

    for entry in doc.get("variants_detailed") or []:
        if not isinstance(entry, dict):
            continue
        printings = entry.get("thirdParty") or {}
        label = str(entry.get("type") or "card")
        # The stamp/subtype is what separates unlimited from 1st edition when both
        # are the same finish, so resolution reads it even though the stored
        # `printing` label stays TCGdex's plain type.
        descriptor = _label_text(label, entry.get("subtype"), *_stamps(entry.get("stamp")))
        add(MARKET_SOURCE_FOR["tcgplayer"], printings.get("tcgplayer"), label, 3, descriptor)
        add(MARKET_SOURCE_FOR["cardmarket"], printings.get("cardmarket"), label, 3, descriptor)

    out: list[ExternalId] = []
    for (source, external_id) in sorted(claims):
        # variant -> the label of the most specific claim naming it. Reading the
        # claims in priority order and keeping the first label needs no lookback.
        labels: dict[str, str] = {}
        for _, label, variant in sorted(claims[(source, external_id)], key=lambda c: -c[0]):
            if variant is not None:
                labels.setdefault(variant, label)
        if not labels:
            out.append(ExternalId(None, source, external_id, None))
            continue
        for variant, label in sorted(labels.items()):
            out.append(
                ExternalId(
                    card_key=card_key(lang, set_id, local_id, variant),
                    source_id=source,
                    external_id=external_id,
                    printing=label,
                )
            )
    return tuple(out)


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@register
class TcgdexMeta(Adapter):
    source_id = "tcgdex_meta"
    access_basis = "official_api"
    permitted_use = "display_with_attribution"

    # --- fetch -------------------------------------------------------------
    def _json(self, path: str, *, attempts: int = 4) -> Any:
        """GET a TCGdex path, rejecting the edge's 200-with-plain-text failure."""
        url = f"{self.cfg.base_url.rstrip('/')}{path}"
        last: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                # The base adapter's own retry would double this loop's attempts and
                # sleeps; one attempt here, five at this level.
                resp = self.get(url, timeout=30, attempts=1)
            except requests.HTTPError as exc:
                if "404" in str(exc):
                    raise RuntimeError(f"tcgdex has no {path}") from exc
                last = exc
            except Exception as exc:  # noqa: BLE001 - retried below
                last = exc
            else:
                try:
                    doc = resp.json()
                except ValueError:
                    last = RuntimeError(f"tcgdex {path}: non-JSON body {resp.text[:40]!r}")
                else:
                    if isinstance(doc, (list, dict)):
                        return doc
                    last = RuntimeError(f"tcgdex {path}: unexpected {type(doc).__name__}")
            # ~1.5s, 2.2s, 3.4s: a 24k-request crawl cannot afford a minute per
            # flaky set, and a card that still fails is retried on the next run.
            time.sleep(min(8.0, 1.5 ** attempt))
            log.warning("tcgdex %s: attempt %d/%d failed (%s)", path, attempt, attempts, last)
        raise RuntimeError(f"tcgdex: giving up on {path}") from last

    def sets(self) -> list[dict[str, Any]]:
        return list(self._json("/en/sets"))

    def set_detail(self, set_id: str) -> dict[str, Any]:
        return dict(self._json(f"/en/sets/{set_id}"))

    def card(self, card_id: str) -> dict[str, Any]:
        return dict(self._json(f"/en/cards/{card_id}"))

    def health(self) -> tuple[bool, str]:
        try:
            doc = self._json("/en/sets", attempts=2)
            return True, f"{len(doc)} sets"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
