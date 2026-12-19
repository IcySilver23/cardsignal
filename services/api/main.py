"""CardSignal API and card page.

    .venv/Scripts/python.exe scripts/serve_api.py            # http://127.0.0.1:8000
    .venv/Scripts/python.exe scripts/serve_api.py --port 8010

Routes:
    GET /                                  search page (HTML)
    GET /cards/{card_key}                  one card: image, facts, prices (HTML)
    GET /api/v1/system/status              what the database holds
    GET /api/v1/system/coverage            what the mapper resolved, and why not the rest
    GET /api/v1/cards/search?q=&limit=&offset=  search as JSON, pageable
    GET /api/v1/cards/showcase?limit=      artwork-bearing cards across sets
    GET /api/v1/cards/movers?limit=        biggest clean 90-print gains across the catalogue
    GET /api/v1/cards/{card_key}           one card as JSON
    POST /api/v1/ask                       question answered by the local model from stored rows
    GET /api/v1/market/{card_key}/series   daily price bars for one card
    GET /api/v1/grading/worth?limit=       cards ranked by PSA 10 guide value minus raw price
    GET /api/v1/buy?budget=                cards that fell and still trade
    GET /api/v1/forecast                  the rise-or-sink direction model, its back-test and gate
    GET /api/v1/forecast/cards            cards predicted to rise or sink, by chance
    GET /api/v1/holdings?chance=           your cards, each with a grade-or-sell plan and a
                                           chance of a 10 (observed per set, or your figure)
    GET /api/v1/holdings/backup            download the collection as a JSON backup file
    POST /api/v1/holdings                  mark a card as owned
    DELETE /api/v1/holdings/{card_key}     stop counting a card as owned
    GET /api/v1/watchlist                  watched cards, their newest signal and alert rules
    POST /api/v1/watchlist                 add a card to the watch list
    DELETE /api/v1/watchlist/{card_key}    remove a watched card and its rules
    GET /api/v1/alerts                     alert rules whose condition is met today
    POST /api/v1/alerts                    add a price-level or move rule (watches the card)
    DELETE /api/v1/alerts/{rule_id}        remove one alert rule
    GET /api/v1/cards/{card_key}/psa-specs PSA spec candidates for one card (one request)
    POST /api/v1/cards/{card_key}/psa-spec store the spec you picked and read its rate
    GET /ui/                               the discovery site (static, no build step)
"""

from __future__ import annotations

import html
import math
import sqlite3
from collections.abc import Iterator
from typing import Annotated, Any
from urllib.parse import quote_plus

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from packages.common import db
from services.api import ask as ask_service
from services.api import collection_backup, queries
from services.api import watchlist as watch_queries
from services.workers import card_pop, grading_postage

app = FastAPI(title="CardSignal AI", version="0.1.0")

ATTRIBUTION = "Card metadata via TCGdex · prices via TCGplayer (TCGCSV) and Cardmarket"

CSS = """
*{box-sizing:border-box}
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#111416;color:#e8eaed}
header{padding:18px 24px;border-bottom:1px solid #24292e;display:flex;align-items:baseline;gap:12px}
header h1{font-size:17px;margin:0;letter-spacing:.01em}
header a{color:inherit;text-decoration:none}
.muted{color:#8b949e;font-size:12.5px}
form{display:flex;gap:8px;padding:18px 24px 0;max-width:900px}
input[type=search]{flex:1;padding:9px 11px;background:#161b20;border:1px solid #2b3238;border-radius:7px;color:inherit;font:inherit}
button{padding:9px 16px;background:#2f6feb;border:0;border-radius:7px;color:#fff;font:inherit;cursor:pointer}
main{padding:16px 24px 40px;max-width:1200px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:14px;margin-top:14px}
a.card{display:block;background:#161b20;border:1px solid #24292e;border-radius:9px;padding:8px;color:inherit;text-decoration:none}
a.card:hover{border-color:#3d444d}
a.card img{width:100%;display:block;border-radius:5px;background:#0b0e10}
a.card .name{font-weight:600;margin-top:7px;font-size:13.5px}
a.card .meta{color:#8b949e;font-size:11.5px;margin-top:2px}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border:1px solid #2f363d;border-radius:999px;color:#adbac7;margin-top:5px}
.note{color:#8b949e;margin-top:14px}
.pager{display:flex;gap:14px;align-items:center;margin-top:20px;font-size:13.5px}
.pager a{color:#7aa2f7;text-decoration:none}
.pager a:hover{text-decoration:underline}
.detail{display:grid;grid-template-columns:280px 1fr;gap:26px;margin-top:18px;align-items:start}
.detail img{width:100%;border-radius:10px;border:1px solid #24292e}
table{border-collapse:collapse;width:100%;margin-top:14px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid #21262d;font-size:13px;vertical-align:top}
thead th{color:#8b949e;font-weight:500;font-size:11.5px;text-transform:uppercase;letter-spacing:.04em}
.chart{margin-top:14px;background:#0f1216;border:1px solid #24292e;border-radius:9px;padding:10px}
.chart svg{display:block;width:100%;height:170px}
.chart line{stroke:#7aa2f7;stroke-width:1.4;vector-effect:non-scaling-stroke}
.chart line.interp{stroke:#6e7681;stroke-dasharray:3 3}
.chart .cap{color:#8b949e;font-size:11.5px;margin-top:8px}
footer{padding:16px 24px;border-top:1px solid #24292e;color:#6e7681;font-size:12px}
@media (max-width:640px){.detail{grid-template-columns:1fr}}
"""


def get_conn() -> Iterator[sqlite3.Connection]:
    # FastAPI runs this sync dependency and the route in threadpool workers that are
    # not guaranteed to be the same thread, so the connection must not be pinned to
    # the thread that opened it. It is still one connection per request, never shared.
    conn = db.connect(readonly=True, check_same_thread=False)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]


def get_writer() -> Iterator[sqlite3.Connection]:
    """A writable connection, for the two things the site stores itself.

    Your cards (mark, remove) and the PSA spec you pick for a card. Every read still goes
    through a read-only connection, so a page request cannot write: the write routes are
    the only callers, and each takes a card key and nothing else (plus a spec id for the
    pick, which is checked against PSA before it is stored).
    """
    conn = db.connect(check_same_thread=False)
    try:
        yield conn
    finally:
        conn.close()


Writer = Annotated[sqlite3.Connection, Depends(get_writer)]

# Cards per page. The summary line reports the full match count alongside it, so
# a common name reads "138 results · showing 1–48" rather than "48 results".
PAGE_SIZE = 48


def _layout(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body>"
        '<header><a href="/"><h1>CardSignal AI</h1></a>'
        '<span class="muted">catalogue</span>'
        '<a class="muted" href="/ui/" style="margin-left:auto">discovery site →</a>'
        "</header>"
        f"{body}<footer>{html.escape(ATTRIBUTION)}</footer></body></html>"
    )


def _card_tile(card: dict[str, Any]) -> str:
    name = html.escape(str(card["name"]))
    image = card.get("image_url") or ""
    picture = (
        f'<img loading="lazy" src="{html.escape(str(image))}" alt="{name}">'
        if image
        else '<span class="tag">no image</span>'
    )
    set_name = html.escape(str(card.get("set_name") or card["set_id"]))
    number = html.escape(f'{card["set_id"]} {card["local_id"]}')
    return (
        f'<a class="card" href="/cards/{html.escape(str(card["card_key"]))}">{picture}'
        f'<div class="name">{name}</div>'
        f'<div class="meta">{set_name} · {number}</div>'
        f'<span class="tag">{html.escape(str(card["variant"]))}</span></a>'
    )


def _price_chart(series: list[dict[str, Any]]) -> str:
    """The card's primary series drawn as plain SVG segments.

    `queries.card_series` marks one series primary: the product the card's headline
    price comes from, so the chart under the price is drawn from the same bars. A card
    can carry several products (pattern foils, staged printings, another marketplace in
    another currency), and drawing whichever came first would show a master-ball reverse
    as if it were the card's price.

    A segment that lands on a carried day is dashed, so a gap in the observations reads
    as a gap instead of a price that quietly did not move. Values only — the page says
    which source, currency and date range they came from underneath.
    """
    candidates = [
        (entry, [point for point in entry["points"] if point["market"] is not None])
        for entry in series
    ]
    candidates = [pair for pair in candidates if len(pair[1]) > 1]
    if not candidates:
        return ""
    entry, points = next(
        (pair for pair in candidates if pair[0].get("primary")),
        max(candidates, key=lambda pair: len(pair[1])),
    )

    values = [float(point["market"]) for point in points]
    low, high = min(values), max(values)
    span = (high - low) or 1.0
    width, height, pad = 720.0, 160.0, 8.0
    step = (width - 2 * pad) / (len(points) - 1)

    def place(index: int, price: float) -> tuple[float, float]:
        return pad + index * step, pad + (height - 2 * pad) * (1 - (price - low) / span)

    segments = []
    x0, y0 = place(0, values[0])
    for index in range(1, len(points)):
        x1, y1 = place(index, values[index])
        css = "interp" if points[index]["is_interpolated"] else ""
        segments.append(
            f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" '
            f'class="{css}"/>'
        )
        x0, y0 = x1, y1

    carried = sum(1 for point in points if point["is_interpolated"])
    override = (
        " · printing override"
        if entry.get("mapping_method") == "id+printing-override"
        else ""
    )
    caption = (
        f'{len(points):,} points · {points[0]["date"]} → {points[-1]["date"]} · '
        f'{html.escape(str(entry["source_id"]))} '
        f'{html.escape(str(entry["printing"] or "default"))}{override} · '
        f'{html.escape(str(entry["currency"]))} · {carried:,} carried days · '
        f"low {low:,.2f} / high {high:,.2f}"
    )
    return (
        f'<div class="chart"><svg viewBox="0 0 {width:.0f} {height:.0f}" '
        f'preserveAspectRatio="none" role="img" aria-label="Price history">'
        f'{"".join(segments)}</svg><div class="cap">{caption}</div></div>'
    )


STATIC_DIR = Path(__file__).with_name("static")


class NoCacheStaticFiles(StaticFiles):
    """The UI is edited constantly, so every file asks the browser to revalidate.

    The header has to be set on the response the mount builds, before it is sent: a
    middleware that sets it after `call_next` reaches a normal GET but not a HEAD, and
    it was that missing header that let a tab keep serving an edited script.
    """

    async def get_response(self, path: str, scope) -> Any:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


@app.middleware("http")
async def revalidate_static(request, call_next):
    """Belt and braces for any other /ui route: ask for revalidation, never pin."""
    response = await call_next(request)
    if request.url.path.startswith("/ui"):
        response.headers["Cache-Control"] = "no-cache"
    return response


app.mount("/ui", NoCacheStaticFiles(directory=STATIC_DIR, html=True), name="ui")


def _pager(text: str, page: int, pages: int) -> str:
    """Links to the neighbouring pages, so every match is reachable by clicking."""
    if pages <= 1:
        return ""
    query = quote_plus(text)

    def link(target: int, label: str) -> str:
        return f'<a href="/?q={query}&amp;page={target}">{label}</a>'

    parts: list[str] = []
    if page > 1:
        parts.append(link(page - 1, "← previous"))
    parts.append(f'<span class="muted">page {page:,} of {pages:,}</span>')
    if page < pages:
        parts.append(link(page + 1, "next →"))
    return f'<p class="pager">{" ".join(parts)}</p>'


@app.get("/api/v1/system/status")
def system_status(conn: Conn) -> dict[str, Any]:
    return {"db": "ok", **queries.status_snapshot(conn)}


@app.get("/api/v1/system/coverage")
def system_coverage(conn: Conn) -> dict[str, Any]:
    """What the mapper resolved, what it did not, and why.

    The bar half (cards with 30/60/90 days, cards with a USD price) is deliberately
    not served here: it reads all 4.5M bars and measured 9 s idle against 87 s while
    the catalogue crawl was writing — not something to hold a request thread for.
    `scripts/coverage.py` prints it until the per-card counts are materialised.
    """
    return queries.coverage(conn)


@app.get("/api/v1/cards")
def api_catalogue(
    conn: Conn,
    limit: Annotated[int, Query(ge=0, le=200)] = 60,
    offset: Annotated[int, Query(ge=0)] = 0,
    filter: str = "all",
    order: str = "change",
) -> dict[str, Any]:
    """Every card, paged. `total` is the size of the filtered catalogue.

    `limit=0` returns the counts and no rows, which is how a page header asks "how
    many cards are there" without pulling a page it will not use.
    """
    return queries.catalogue_page(conn, offset, limit, filter, order)


@app.get("/api/v1/cards/search")
def api_search(
    conn: Conn,
    q: str = "",
    limit: Annotated[int, Query(ge=1, le=200)] = PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """`total` is every match; `results` is the window `offset`/`limit` asked for.

    Walk a name by repeating the request with `offset` advanced by `returned`
    until it comes back empty (or `offset + returned == total`).
    """
    total = queries.count_cards(conn, q)
    results = queries.search_cards(conn, q, limit, offset) if total else []
    return {
        "query": q,
        "total": total,
        "offset": offset,
        "returned": len(results),
        "results": results,
    }


@app.get("/api/v1/cards/showcase")
def api_showcase(
    conn: Conn, limit: Annotated[int, Query(ge=1, le=400)] = 120
) -> dict[str, Any]:
    """One card per set, newest sets first, all with artwork.

    Declared before `/api/v1/cards/{card_key}`: FastAPI matches in declaration
    order, so the parameterised route would otherwise swallow `showcase`.
    """
    results = queries.showcase_cards(conn, limit)
    return {"returned": len(results), "results": results}


@app.get("/api/v1/cards/movers")
def api_movers(
    conn: Conn, limit: Annotated[int, Query(ge=1, le=25)] = 3
) -> dict[str, Any]:
    """Biggest clean 90-print gains across the catalogue, with the rule that chose them.

    Declared before `/api/v1/cards/{card_key}` so the fixed path is not read as a key.
    """
    return queries.top_movers(conn, limit)


@app.get("/api/v1/grading/worth")
def api_grading_worth(
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=500)] = 120,
    fresh_days: Annotated[int, Query(ge=0, le=3650)] = queries.DEFAULT_FRESH_DAYS,
    max_raw: Annotated[float | None, Query(gt=0, le=1000000)] = None,
) -> dict[str, Any]:
    """Cards ranked by expected profit at PSA, largest first.

    Expected profit is the chance of a 10 times what you keep at grade 10, plus the rest
    times what you keep at grade 9, minus the grading fee, postage, supplies and what you
    keep selling raw today. A card with no observed chance of a 10, no grade 9 value or
    no PSA fee is listed under `unranked` with the reason, not given a guessed number.

    `fresh_days` is the age limit on the raw price, counted back from the day the guide
    value was read; 0 means no limit. The payload reports the rule that ran, how many
    cards it left out, the verdict totals and the assumptions, and says in `note` that
    grade numbers are guide values and not sales unless a row names a sale.

    `max_raw` keeps only cards with a raw USD price below that figure, still ranked by
    expected profit, so `max_raw=10` answers "which card under $10 gives the most
    profit".
    """
    return queries.grading_rank(conn, limit, fresh_days, max_raw)


@app.get("/api/v1/buy")
def api_buy(
    conn: Conn,
    budget: Annotated[float, Query(ge=1, le=100000)] = 100.0,
    limit: Annotated[int, Query(ge=1, le=500)] = 60,
) -> dict[str, Any]:
    """Cards near the bottom of their own 365-day range that still trade.

    The rule is fixed in `queries.buy_rank` and returned with the rows, along with how
    many cards pass it out of how many are priced, so the page prints the rule it ran.
    `rule.baseline.clears_all` counts the rows that clear the three bars; they are
    called signals (`signals_proven = true`) only when the stored back-test passed its
    gate under the same budget. `backtest` carries that test and its measured reason.
    """
    return queries.buy_rank(conn, budget, limit)


@app.get("/api/v1/buy/backtest")
def api_buy_backtest(conn: Conn) -> dict[str, Any]:
    """The buy screen's 90-day back-test after sale fees, its gate and its period table.

    `status` is `passed` only when the signals beat the liquid baseline under the gate;
    otherwise it is `failed` or `not_built`, and `reason` gives the measured numbers.
    """
    return queries.buy_backtest_report(conn)


@app.get("/api/v1/forecast")
def api_forecast(conn: Conn) -> dict[str, Any]:
    """The latest 90-day direction model, its back-test on cards it had not seen, and its gate.

    `status` is `published` when at least one direction beat the base rate out of
    sample; otherwise it is `refused` and `reason` carries the measured numbers. Each
    card's own position (a call, a chance with no clear direction, or why it has none)
    rides in the card payload.
    """
    return queries.forecast_report(conn)


@app.get("/api/v1/forecast/cards")
def api_forecast_cards(
    conn: Conn,
    direction: str = "rise",
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """Cards with a published call in one direction, by chance."""
    if direction not in ("rise", "sink"):
        raise HTTPException(status_code=400, detail="direction must be rise or sink")
    return queries.forecast_cards(conn, direction, limit, offset)


class AskIn(BaseModel):
    """One question for Ask AI. Nothing else is accepted."""

    question: str


@app.post("/api/v1/ask")
def api_ask(payload: AskIn, conn: Conn) -> dict[str, Any]:
    """Answer from stored rows through the local Ollama model.

    The model gets a read-only data bundle and never sees SQL. Every number in its
    reply is checked against that bundle. No question is stored or logged.
    """
    collection_backup.restore_if_empty(conn)
    try:
        return ask_service.answer(conn, payload.question)
    except ask_service.AskError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail) from error


class SpecIn(BaseModel):
    """The PSA spec the owner picked for a card, and the label they saw beside it."""

    spec_id: str
    label: str | None = None


@app.get("/api/v1/cards/{card_key}/psa-specs")
def api_psa_specs(card_key: str, conn: Conn) -> dict[str, Any]:
    """PSA spec candidates for a card, from its own set (one request to CompsAPI)."""
    card = queries.card_brief(conn, card_key)
    if card is None:
        raise HTTPException(status_code=404, detail=f"no card with key {card_key}")
    try:
        here, elsewhere = card_pop.candidates(card)
    except card_pop.MissingCredential as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except card_pop.ApiError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return {
        "card_key": card_key,
        "query": card_pop.query_for(card),
        "results": [
            {**candidate, "label": card_pop.label_for(candidate)} for candidate in here
        ],
        "hidden": len(elsewhere),
    }


@app.post("/api/v1/cards/{card_key}/psa-spec")
def api_choose_psa_spec(card_key: str, payload: SpecIn, writer: Writer) -> dict[str, Any]:
    """Store the spec you picked and read its population (two requests to CompsAPI).

    The spec is read back from PSA before it is saved, so an id that does not answer is
    never stored. The rate is stored with it, so the page shows the card's own rate at
    once instead of waiting for the next import.
    """
    card = queries.card_brief(writer, card_key)
    if card is None:
        raise HTTPException(status_code=404, detail=f"no card with key {card_key}")
    spec_id = payload.spec_id.strip()
    if not spec_id.isdigit():
        raise HTTPException(status_code=400, detail="a PSA spec id is a number")
    try:
        report = card_pop.fetch_spec(spec_id)
        label = (payload.label or "").strip()[:200] or f"spec {spec_id}"
        row = card_pop.from_spec(card, report, label)
    except card_pop.MissingCredential as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except card_pop.ApiError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except card_pop.Refusal as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if str(row["spec_id"]) != spec_id:
        raise HTTPException(
            status_code=422,
            detail=f"spec {spec_id} answered as {row['spec_id']!r}; nothing stored",
        )
    card_pop.store_spec(writer, card_key, spec_id, label)
    card_pop.store_population(writer, row, db.utcnow()[:10])
    return {
        "card_key": card_key,
        "spec_id": spec_id,
        "label": label,
        "rate": row["rate"],
        "ten_count": row["ten_count"],
        "graded_total": row["graded_total"],
    }


class HoldingIn(BaseModel):
    """A card to mark as owned. Nothing else is accepted: the collection is a set of cards."""

    card_key: str


class BackupHoldingIn(BaseModel):
    """One card from an uploaded backup file. Extra display fields are ignored."""

    card_key: str
    paid_usd: float | None = None
    added_at: str | None = None


class BackupIn(BaseModel):
    """The downloaded backup file shape: a list of owned cards."""

    holdings: list[BackupHoldingIn]


@app.get("/api/v1/holdings")
def api_holdings(
    conn: Conn,
    chance: Annotated[float | None, Query(ge=0, le=1)] = None,
) -> dict[str, Any]:
    """Your cards, each with a grade-or-sell-raw plan.

    No `chance`: each card uses the observed PSA 10 rate of its set. With `chance`, that
    figure replaces every row's rate, because the owner asked for their own number.
    If the holding table is empty and a collection backup exists with cards that are
    in the catalogue, the backup is restored first.
    """
    collection_backup.restore_if_empty(conn)
    return queries.holdings(conn, chance)


@app.get("/api/v1/holdings/backup")
def api_holdings_backup(conn: Conn) -> Response:
    """Download the collection as a JSON backup file the owner can keep elsewhere.

    The file has the same shape as the automatic backup, with one row per owned card.
    An empty table restores the old backup first, the same as the My cards read.
    """
    collection_backup.restore_if_empty(conn)
    filename, content = collection_backup.backup_download(conn)
    return Response(
        content=content.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/v1/holdings/restore")
def api_restore_holdings(payload: BackupIn, writer: Writer) -> dict[str, Any]:
    """Add cards from an uploaded backup file to the collection.

    Existing cards stay; duplicate cards are ignored. Cards not in the catalogue are
    skipped and counted. The automatic backup is saved from the merged collection.
    """
    return collection_backup.restore_from_holdings(
        writer, [item.model_dump() for item in payload.holdings]
    )


@app.post("/api/v1/holdings")
def api_add_holding(payload: HoldingIn, writer: Writer) -> dict[str, Any]:
    """Mark one card as owned. Adding a card twice is not an error.

    If the holding table was wiped, restore the old backup before the insert. Otherwise
    the new add would save a backup with only this card and lose the old collection.
    """
    collection_backup.restore_if_empty(writer)
    if not queries.card_exists(writer, payload.card_key):
        raise HTTPException(status_code=404, detail=f"no card with key {payload.card_key}")
    writer.execute(
        "INSERT OR IGNORE INTO holding (card_key, added_at) VALUES (?, ?)",
        (payload.card_key, db.utcnow()),
    )
    writer.commit()
    collection_backup.save_collection_backup(writer)
    return {"card_key": payload.card_key, "owned": True, "total": _holding_count(writer)}


@app.delete("/api/v1/holdings/{card_key}")
def api_remove_holding(card_key: str, writer: Writer) -> dict[str, Any]:
    """Stop counting one card as owned. Removing a card that is not owned is not an error."""
    writer.execute("DELETE FROM holding WHERE card_key = ?", (card_key,))
    writer.commit()
    collection_backup.save_collection_backup(writer)
    return {"card_key": card_key, "owned": False, "total": _holding_count(writer)}


class PostageIn(BaseModel):
    """The postage to the grader, as the owner sets it on a page.

    It must be a real number: an infinity or a not-a-number would pass through the
    arithmetic as a value and turn every cost and verdict on the page into a false one.
    The route checks that itself, because the validation error for such a number cannot
    be written as JSON either.
    """

    company: str = "PSA"
    to_grader: float


@app.get("/api/v1/grading/postage")
def api_postage(conn: Conn) -> dict[str, Any]:
    """What postage is recorded now, per direction, with the day the owner set it."""
    return queries.postage_state(conn)


@app.post("/api/v1/grading/postage")
def api_set_postage(payload: PostageIn, writer: Writer) -> dict[str, Any]:
    """Record the postage the owner pays, as their own figure with today's date.

    No page backs this number, so it is stored as `source_kind = 'user'`: the pages say
    it is yours, not a company rate. A new figure adds a row, so the old one stays.
    """
    company = payload.company.strip().upper()
    if not math.isfinite(payload.to_grader):
        raise HTTPException(
            status_code=400,
            detail="the postage must be a real amount, not infinity or not-a-number",
        )
    try:
        grading_postage.set_user(writer, company, "to_grader", payload.to_grader)
    except grading_postage.Refusal as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return queries.postage_state(writer, company)


class WatchIn(BaseModel):
    """A card to add to the watch list."""

    card_key: str


class AlertIn(BaseModel):
    """A rule on one watched card: price level, 30/90-print move or direction change."""

    card_key: str
    kind: str
    threshold: float | None = None


@app.get("/api/v1/watchlist")
def api_watchlist(conn: Conn) -> dict[str, Any]:
    """Watched cards, each with its newest stored signal and alert rules."""
    return watch_queries.watchlist(conn)


@app.post("/api/v1/watchlist")
def api_add_watch(payload: WatchIn, writer: Writer) -> dict[str, Any]:
    """Add one card to the watch list. Adding it twice is not an error."""
    if not queries.card_exists(writer, payload.card_key):
        raise HTTPException(status_code=404, detail=f"no card with key {payload.card_key}")
    total = watch_queries.add_watch(writer, payload.card_key)
    return {"card_key": payload.card_key, "watched": True, "total": total}


@app.delete("/api/v1/watchlist/{card_key}")
def api_remove_watch(card_key: str, writer: Writer) -> dict[str, Any]:
    """Remove one watched card and the rules attached to it."""
    total, removed_rules = watch_queries.remove_watch(writer, card_key)
    return {
        "card_key": card_key,
        "watched": False,
        "total": total,
        "rules_removed": removed_rules,
    }


@app.get("/api/v1/alerts")
def api_alerts(conn: Conn) -> dict[str, Any]:
    """Alert rules whose condition the newest stored signal meets."""
    return watch_queries.alerts(conn)


@app.post("/api/v1/alerts")
def api_add_alert(payload: AlertIn, writer: Writer) -> dict[str, Any]:
    """Add an alert rule and watch its card. A rule with no current observation is
    stored, reported as not met, and names what is missing; it is never filled in."""
    if not queries.card_exists(writer, payload.card_key):
        raise HTTPException(status_code=404, detail=f"no card with key {payload.card_key}")
    if payload.threshold is not None and not math.isfinite(payload.threshold):
        raise HTTPException(
            status_code=400,
            detail="the alert threshold must be a real number, not infinity or not-a-number",
        )
    try:
        return watch_queries.add_rule(writer, payload.card_key, payload.kind, payload.threshold)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.delete("/api/v1/alerts/{rule_id}")
def api_remove_alert(rule_id: int, writer: Writer) -> dict[str, Any]:
    """Remove one alert rule."""
    deleted, total = watch_queries.remove_rule(writer, rule_id)
    return {"rule_id": rule_id, "deleted": deleted, "total_rules": total}


def _holding_count(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM holding").fetchone()
    return int(row[0]) if row else 0


@app.get("/api/v1/cards/{card_key}")
def api_card(card_key: str, conn: Conn) -> dict[str, Any]:
    card = queries.card_detail(conn, card_key)
    if card is None:
        raise HTTPException(status_code=404, detail=f"no card with key {card_key}")
    return card


@app.get("/api/v1/market/{card_key}/series")
def api_series(
    card_key: str,
    conn: Conn,
    days: Annotated[int, Query(ge=0, le=4000)] = 0,
) -> dict[str, Any]:
    """Daily bars for one card, per mapped marketplace product.

    `days` trims each series to its own last `days` days of bars, so a card whose data
    stops two months ago still returns those two months instead of an empty answer.
    0 (the default) returns the whole archive: the card page draws every bar the
    catalogue holds, not the last year of them.
    """
    if not queries.card_exists(conn, card_key):
        raise HTTPException(status_code=404, detail=f"no card with key {card_key}")
    return queries.card_series(conn, card_key, days)


@app.get("/", response_class=HTMLResponse)
def search_page(
    conn: Conn, q: str = "", page: Annotated[int, Query(ge=1)] = 1
) -> HTMLResponse:
    text = q.strip()
    if text:
        total = queries.count_cards(conn, text)
        if total:
            pages = max(1, -(-total // PAGE_SIZE))
            current = min(page, pages)  # a page past the end shows the last one
            results = queries.search_cards(
                conn, text, PAGE_SIZE, offset=(current - 1) * PAGE_SIZE
            )
            start = (current - 1) * PAGE_SIZE + 1
            summary = f'{total:,} result{"s" if total != 1 else ""} for “{html.escape(text)}”'
            if total > len(results):
                summary += f" · showing {start:,}–{start + len(results) - 1:,}"
            grid = (
                f'<div class="grid">{"".join(_card_tile(card) for card in results)}</div>'
                + _pager(text, current, pages)
            )
        else:
            size = queries.catalogue_size(conn)
            summary = (
                f'No card matches “{html.escape(text)}”. The catalogue holds '
                f'{size["cards"]:,} cards across {size["sets"]:,} sets.'
            )
            grid = ""
    else:
        status = queries.status_snapshot(conn)
        progress = queries.catalogue_progress(conn)
        summary = (
            f'{status["cards"]:,} cards · {status["sets"]:,} sets · '
            f'{progress["sets_imported"]:,} of {progress["sets_total"]:,} sets imported · '
            f'{status["products"]:,} market products · '
            f'{status["mapped_products"]:,} mapped'
        )
        grid = '<p class="note">Search by card name, for example “charizard”.</p>'

    body = (
        f'<form method="get" action="/">'
        f'<input type="search" name="q" value="{html.escape(q)}" '
        f'placeholder="Card name…" autofocus><button>Search</button></form>'
        f'<main><p class="muted">{summary}</p>{grid}</main>'
    )
    return HTMLResponse(_layout("CardSignal AI — cards", body))


@app.get("/cards/{card_key}", response_class=HTMLResponse)
def card_page(conn: Conn, card_key: str) -> HTMLResponse:
    card = queries.card_detail(conn, card_key)
    if card is None:
        return HTMLResponse(
            _layout(
                "CardSignal AI — not found",
                '<main><p class="note">No card with that key.</p>'
                '<p><a href="/">Back to search</a></p></main>',
            ),
            status_code=404,
        )

    name = html.escape(str(card["name"]))
    image = card.get("image_url_large") or card.get("image_url") or ""
    picture = f'<img src="{html.escape(str(image))}" alt="{name}">' if image else ""

    facts = [
        ("Set", f'{card.get("set_name") or card["set_id"]} ({card["set_id"]})'),
        ("Number", card["local_id"]),
        ("Variant", card["variant"]),
        ("Rarity", card.get("rarity")),
        ("Illustrator", card.get("illustrator")),
        ("Type", card.get("supertype")),
        ("Stage", card.get("subtypes")),
        ("Pokédex", card.get("national_pokedex_numbers")),
        ("Regulation mark", card.get("regulation_mark")),
        ("Released", card.get("release_date")),
        ("Metadata fetched", card.get("metadata_fetched_at")),
        ("Card key", card["card_key"]),
    ]
    rows = "".join(
        f"<tr><th>{html.escape(label)}</th>"
        f"<td>{html.escape(str(value)) if value else '—'}</td></tr>"
        for label, value in facts
    )

    if card["prices"]:
        price_rows = "".join(
            f"<tr><td>{html.escape(str(p['source_id']))}</td>"
            f"<td>{html.escape(str(p['price_kind']).replace('_', ' '))}</td>"
            f"<td>{float(p['value']):,.2f} {html.escape(str(p['currency']))}</td>"
            f"<td>{html.escape(str(p['observed_date']))}</td></tr>"
            for p in card["prices"]
        )
        prices = (
            "<table><thead><tr><th>Source</th><th>Kind</th><th>Value</th>"
            f"<th>Observed</th></tr></thead><tbody>{price_rows}</tbody></table>"
        )
    else:
        progress = queries.mapping_progress(conn)
        prices = (
            f'<p class="note">No prices connected to this card yet: '
            f'{progress["mapped_products"]:,} of {progress["products"]:,} market products are '
            f"mapped to card rows, and none of them names this card. A card gets prices "
            f"once the catalogue carries a marketplace id for one of its printings.</p>"
        )

    chart = _price_chart(queries.card_series(conn, card_key)["series"])
    body = (
        f'<main><p class="muted"><a href="/">← search</a></p>'
        f'<h2 style="margin:6px 0 0;font-size:22px">{name}</h2>'
        f'<div class="detail"><div>{picture}</div>'
        f'<div><table><tbody>{rows}</tbody></table>{chart}{prices}</div></div></main>'
    )
    return HTMLResponse(_layout(f"{name} — CardSignal", body))
