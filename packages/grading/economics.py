"""Grading arithmetic: what a slab sells for, what the grade cost, and where it breaks even.

Roadmap item 4. Two rules from `docs/GRADING_ENGINE_DESIGN.md` govern this module:

1. Every number is either an observation or an assumption that is printed next to the
   result. The graded value is a median of imported sales, the fee and both postage legs
   come from `grading_company_spec`, and the sell-side costs are the named assumptions
   below. Nothing is defaulted silently.
2. The engine may refuse. No graded sale for the card, no raw price, no fee row for the
   company, a currency that does not match, a fee with a missing postage leg: each is a
   refusal with a reason, and a refusal is a supported answer, not an error.

The only operation is subtraction:
    net(g)    = median(g) × (1 − sell fee) − fixed fee − graded shipping
    cost      = grading fee + outbound postage + return postage + supplies
    profit(g) = net(g) − cost − net(raw)
so the break-even grade is the lowest grade whose profit is not negative. A grade whose
profit is negative is shown as negative: an honest ladder is more useful than one that
starts at zero.

Not modelled here, and said so on the page: upcharge risk, insurance, turnaround time and
the probability of each grade. Those need the submission planner, not a price ladder.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from statistics import median as median_of
from typing import Any

# The one set of assumptions the arithmetic needs that no grading company publishes for
# us: what it costs to sell the card afterwards. They match `docs/GRADING_ENGINE_DESIGN.md`
# §1.1 and are printed beside every ladder so a reader can check or change them.
SELL_FEE_PCT = 0.1325
SELL_FEE_FIXED = 0.30
SHIP_RAW = 5.00
SHIP_GRADED = 8.00
SUPPLIES = 1.50

STALE_DAYS = 90


@dataclass(frozen=True)
class Assumptions:
    sell_fee_pct: float = SELL_FEE_PCT
    sell_fee_fixed: float = SELL_FEE_FIXED
    ship_raw: float = SHIP_RAW
    ship_graded: float = SHIP_GRADED
    supplies: float = SUPPLIES

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


DEFAULT_ASSUMPTIONS = Assumptions()


def _round(value: float) -> float:
    return round(value, 2)


def net_sale(price: float, *, shipping: float, assumptions: Assumptions) -> float:
    """What the seller keeps from a sale at `price`."""
    return _round(
        price * (1 - assumptions.sell_fee_pct) - assumptions.sell_fee_fixed - shipping
    )


def grade_label(grade: float) -> str:
    return f"{grade:g}"


def pick_postage(
    rows: list[dict[str, Any]], *, cards: int = 1, value: float | None = None
) -> dict[str, Any] | None:
    """The postage cell a submission of `cards` cards at `value` falls in.

    A company chart is a grid: a row of item counts against a column of declared values.
    The row is the band that holds `cards`, and the cell is the smallest declared-value
    ceiling that still covers `value`. A NULL ceiling is the chart's open top band, so it
    covers anything and only wins when no narrower band does.

    A number the owner set is not part of a grid: it applies to any value and beats the
    chart, because it is what they actually pay. Nothing is interpolated between cells.
    """
    usable = [
        row
        for row in rows
        if int(row.get("min_cards") or 1) <= cards
        and (row.get("max_cards") is None or int(row["max_cards"]) >= cards)
    ]
    mine = [row for row in usable if str(row.get("source_kind") or "published") == "user"]
    if mine:
        return mine[0]
    wanted = float(value or 0.0)
    covering = [
        row
        for row in usable
        if row.get("max_insured_value") is None
        or float(row["max_insured_value"]) >= wanted
    ]
    if not covering:
        return None
    return min(
        covering,
        key=lambda row: (
            float("inf") if row.get("max_insured_value") is None else float(row["max_insured_value"])
        ),
    )


def _leg(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """One postage leg as the page reports it: the amount and where the amount came from."""
    if row is None:
        return None
    return {
        "amount": _round(float(row["amount"])),
        "method": row.get("method"),
        "basis": str(row.get("source_kind") or "published"),
        "source_url": row.get("source_url"),
        "verified_at": row.get("verified_at"),
        "min_cards": row.get("min_cards"),
        "max_cards": row.get("max_cards"),
        "max_insured_value": row.get("max_insured_value"),
    }


def ladder(
    *,
    company: str,
    fee_row: dict[str, Any],
    sales: list[dict[str, Any]],
    raw_price: float,
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS,
    today: date | None = None,
    quotes: list[dict[str, Any]] | None = None,
    postage: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """The grade ladder for one company, its break-even grade, and what it assumed.

    `sales` are the imported sales for that company, each with `grade`, `price` and
    `currency`. The median per grade is the value used: one sale is a sale, and the
    ladder says how many it used so a single comp is visible as a single comp.

    `quotes` are published values per grade (PriceCharting), used only for a grade that
    has no sale. Such a row carries `basis="guide"` and the day it was read, so the page
    can say which rows are a valuation and which are a sale.

    `postage` maps `to_grader` and `from_grader` to the company's postage rows. The fee
    row's own two legs are not read: they were the placeholder that made every ladder
    understate the cost, and a number belongs where its source is.
    """
    today = today or date.today()
    refusals: list[str] = []

    usable = [sale for sale in sales if sale.get("currency") == "USD"]
    skipped = len(sales) - len(usable)
    if skipped:
        refusals.append(
            f"{skipped} {company} sale(s) are not in USD, so they are not in this ladder"
        )
    usable_quotes = [quote for quote in (quotes or []) if quote.get("currency") == "USD"]
    if not usable and not usable_quotes:
        refusals.append(f"no {company} sale in USD for this card")

    # The return leg is charged by what the shipment is declared at, and the card is the
    # only thing in this ladder: the top grade's value is what a seller would declare.
    declared = max(
        [float(sale["price"]) for sale in usable]
        + [float(quote["value"]) for quote in usable_quotes],
        default=0.0,
    )
    postage = postage or {}
    to_leg = _leg(pick_postage(postage.get("to_grader") or [], cards=1, value=declared))
    back_leg = _leg(pick_postage(postage.get("from_grader") or [], cards=1, value=declared))
    postage_missing: list[str] = []
    if to_leg is None:
        postage_missing.append("to_grader")
        refusals.append(
            f"no postage to {company} is recorded: {company} publishes no inbound rate "
            f"because you ship it, so this ladder leaves it out and each net and profit "
            f"below is a little too high. Set your own amount on this page."
        )
    if back_leg is None:
        postage_missing.append("from_grader")
        refusals.append(
            f"the {company} return postage chart has no band that covers "
            f"${declared:,.2f} declared, so this ladder leaves the return postage out"
        )

    cost = (
        float(fee_row["fee"])
        + (to_leg["amount"] if to_leg else 0.0)
        + (back_leg["amount"] if back_leg else 0.0)
        + assumptions.supplies
    )
    raw_net = net_sale(raw_price, shipping=assumptions.ship_raw, assumptions=assumptions)

    by_grade: dict[float, list[float]] = {}
    for sale in usable:
        by_grade.setdefault(float(sale["grade"]), []).append(float(sale["price"]))

    quote_by_grade: dict[float, dict[str, Any]] = {}
    for quote in usable_quotes:
        quote_by_grade.setdefault(float(quote["grade"]), quote)

    rows: list[dict[str, Any]] = []
    for grade in sorted(set(by_grade) | set(quote_by_grade), reverse=True):
        quote = None
        if grade in by_grade:
            prices = by_grade[grade]
            value = _round(median_of(prices))
            basis = "sold"
            low, high = _round(min(prices)), _round(max(prices))
        else:
            quote = quote_by_grade[grade]
            value = _round(float(quote["value"]))
            basis = "guide"
            low = high = value
        gross = net_sale(value, shipping=assumptions.ship_graded, assumptions=assumptions)
        profit = _round(gross - cost - raw_net)
        rows.append(
            {
                "grade": grade,
                "label": grade_label(grade),
                "sales": len(by_grade.get(grade, [])),
                "median": value,
                "low": low,
                "high": high,
                "net": gross,
                "profit": profit,
                "break_even": profit >= 0,
                "basis": basis,
                "quote_label": quote["label"] if quote else None,
                "quote_on": quote["observed_on"] if quote else None,
                "quote_url": quote["source_url"] if quote else None,
            }
        )

    guide_rows = [row for row in rows if row["basis"] == "guide"]
    if guide_rows:
        refusals.append(
            f"{len(guide_rows)} grade(s) use a PriceCharting guide value, not a sale"
        )

    # A break-even is a claim about what a grade sells for, so only a sale can set one. A
    # guide value is a price guide's opinion; a break-even built on it would look like a
    # measured fact. If the only grades that clear the cost are guide rows, there is no
    # break-even, and the page says why.
    break_even_row = next(
        (row for row in reversed(rows) if row["profit"] >= 0 and row["basis"] == "sold"),
        None,
    )
    break_even = break_even_row["grade"] if break_even_row else None
    if break_even_row is None and any(row["profit"] >= 0 for row in rows):
        refusals.append(
            "no break-even: the grades that would clear the cost have a guide value, not a sale"
        )

    verified = _as_date(fee_row["verified_at"])
    age_days = (today - verified).days if verified else None
    if age_days is not None and age_days > STALE_DAYS:
        refusals.append(
            f"the {company} {fee_row['tier']} fee was checked {age_days} days ago "
            f"(older than {STALE_DAYS}); confirm it before relying on the break-even"
        )

    return {
        "company": company,
        "tier": fee_row["tier"],
        "fee": _round(float(fee_row["fee"])),
        "ship_out": to_leg["amount"] if to_leg else None,
        "ship_return": back_leg["amount"] if back_leg else None,
        "postage": {
            "to_grader": to_leg,
            "from_grader": back_leg,
            "declared_value_used": _round(declared),
        },
        "supplies": _round(assumptions.supplies),
        "cost": _round(cost),
        "fee_effective": fee_row["effective_date"],
        "fee_source": fee_row["source_url"],
        "fee_verified": fee_row["verified_at"],
        "fee_age_days": age_days,
        "max_declared_value": fee_row.get("max_declared_value"),
        "turnaround_days_max": fee_row.get("turnaround_days_max"),
        "raw": _round(raw_price),
        "raw_net": raw_net,
        "rows": rows,
        "break_even_grade": break_even,
        "postage_missing": postage_missing,
        "refusals": refusals,
        "assumptions": assumptions.as_dict(),
    }


# The collection decision. A card in the owner's hand has two options: sell it raw now, or
# pay to grade it and sell the slab. Both sides of that comparison need a value per grade,
# and almost no card here has a sold slab sale, so this plan is arithmetic on the two guide
# values the source publishes (PSA 10 and a generic 9) and on a chance of a 10 the owner
# sets. It says so in `notes`, and its break-even is a guide-grade break-even, not one
# measured from sales.
GRADE_MARGIN = 10.0


def grade_plan(
    *,
    quotes: list[dict[str, Any]],
    sales: list[dict[str, Any]] | None = None,
    raw_price: float | None,
    raw_currency: str | None,
    fee_row: dict[str, Any] | None = None,
    fee_rows: list[dict[str, Any]] | None = None,
    postage: dict[str, list[dict[str, Any]]] | None = None,
    chance_of_ten: float | None = None,
    raw_refusal: str | None = None,
    raw_note: str | None = None,
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS,
    today: date | None = None,
) -> dict[str, Any]:
    """What to do with one card the owner has: grade it, sell it raw, or not enough data.

    `quotes` are published values per grade (PriceCharting). The 10 is PSA's; the 9 is the
    guide's any-company column, because that is the only 9 the source publishes. The fee
    schedule is therefore PSA's, and the plan says the two values come from different
    columns of the same table. A missing value, a raw price not in USD or no fee schedule
    is a refusal with the reason, never a zero or a borrowed grade.

    `sales` are the slab sales stored for this card. A USD sale of the same company and
    grade beats the guide: the value becomes the median of those sales, with the count
    and the sold dates. The guide stays in the result as `guide_ten` / `guide_nine` and
    as the fallback, and `ten_source` / `nine_source` say which one the arithmetic used.

    `chance_of_ten` is the share of graded copies of this card that came back a 10 when
    the caller has one, or the owner's own figure. With neither, the plan uses 30% and
    says in its notes that 30% is an assumption: a number with a printed status beats a
    missing row. The expected proceeds are `p x net(10) + (1-p) x net(9)`, and the expected
    profit subtracts the grading cost and the proceeds from selling the card raw today.
    """
    today = today or date.today()
    refusals: list[str] = []
    notes: list[str] = []
    # Where the raw price came from, when it is not the marketplace headline: a guide's
    # ungraded value for a printing whose marketplace price is another printing's.
    if raw_note:
        notes.append(raw_note)
    if chance_of_ten is None:
        chance_of_ten = 0.30
        notes.append(
            "no observed PSA 10 rate is stored for this card, so the plan uses 30%: "
            "that is an assumption, not a measurement"
        )
    else:
        chance_of_ten = min(1.0, max(0.0, float(chance_of_ten)))

    usable = [
        quote
        for quote in quotes
        if quote.get("currency") == "USD" and float(quote.get("value") or 0) > 0
    ]
    latest: dict[tuple[str, float], dict[str, Any]] = {}
    for quote in usable:
        key = (str(quote["grading_company"]), float(quote["grade"]))
        current = latest.get(key)
        if current is None or str(quote["observed_on"]) >= str(current["observed_on"]):
            latest[key] = quote

    ten = latest.get(("PSA", 10.0))
    nine = latest.get(("GENERIC", 9.0))
    # Sold slab prices beat the guide where they exist: a median of what people paid for
    # this card in this grade. Both sources are kept, so the page can put one beside the
    # other and the reader can see how far the guide is from a sale.
    ten_sale = _sale_value(sales or [], "PSA", 10.0)
    nine_sale = _sale_value(sales or [], "PSA", 9.0)
    ten_value = ten_sale["value"] if ten_sale else (float(ten["value"]) if ten is not None else None)
    nine_value = (
        nine_sale["value"] if nine_sale else (float(nine["value"]) if nine is not None else None)
    )
    basis = _value_basis(ten_sale, nine_sale)
    # The tier follows the value being declared, which is the grade-10 value: PSA Value
    # caps at $500, so a card whose 10 is worth more must use the next tier up. Picking a
    # tier before the value is known would price a $644 card at the $500 tier.
    if fee_rows is not None:
        fee_row = (
            pick_tier(fee_rows, sales=[{"price": ten_value}])
            if fee_rows and ten_value is not None
            else None
        )
    if raw_price is None or float(raw_price) <= 0:
        # The caller knows why a price was refused; that reason is more useful than the
        # generic one, and it names the numbers that disagreed.
        refusals.append(
            raw_refusal
            or "no observed raw price, so selling raw has no value to compare"
        )
    elif raw_currency not in (None, "USD"):
        refusals.append(f"the raw price is in {raw_currency}; the plan needs USD on both sides")
    if ten_value is None:
        refusals.append("no PSA 10 guide value or sold price is stored for this card")
    if nine_value is None:
        refusals.append("no grade 9 guide value or sold price is stored for this card")
    if fee_row is None:
        refusals.append(
            "no open PSA grading tier covers this card"
            if fee_rows
            else "no PSA grading fee has been imported"
        )

    if refusals:
        # The values are still reported when the guide or the sales hold them: a card
        # with no usable raw price has a 10 and a 9 value, it just has nothing to set
        # them against, and the page can show both while the refusal names the missing
        # side.
        return {
            "verdict": "no_data",
            "refusals": refusals,
            "notes": notes,
            "chance_of_ten": chance_of_ten,
            "basis": basis,
            "guide_ten": round(float(ten["value"]), 2) if ten is not None else None,
            "guide_nine": round(float(nine["value"]), 2) if nine is not None else None,
            "postage_missing": [],
            "ten_value": round(float(ten_value), 2) if ten_value is not None else None,
            "nine_value": round(float(nine_value), 2) if nine_value is not None else None,
            "ten_source": _value_source(ten_sale, ten),
            "nine_source": _value_source(nine_sale, nine),
        }

    raw_value = float(raw_price)
    raw_net = net_sale(raw_value, shipping=assumptions.ship_raw, assumptions=assumptions)

    postage = postage or {}
    to_leg = _leg(pick_postage(postage.get("to_grader") or [], cards=1, value=ten_value))
    back_leg = _leg(
        pick_postage(postage.get("from_grader") or [], cards=1, value=ten_value)
    )
    postage_missing: list[str] = []
    if to_leg is None:
        postage_missing.append("to_grader")
        notes.append(
            "your outbound postage is not set, so the cost leaves it out and the expected "
            "profit is a little too high: set it on this page"
        )
    if back_leg is None:
        postage_missing.append("from_grader")
        notes.append(
            f"the PSA return chart has no band covering ${ten_value:,.0f} declared, so the "
            "cost leaves the return postage out"
        )

    cost = (
        float(fee_row["fee"])
        + (to_leg["amount"] if to_leg else 0.0)
        + (back_leg["amount"] if back_leg else 0.0)
        + assumptions.supplies
    )
    net_ten = net_sale(ten_value, shipping=assumptions.ship_graded, assumptions=assumptions)
    net_nine = net_sale(nine_value, shipping=assumptions.ship_graded, assumptions=assumptions)

    # Every grade the guide holds, for the break-even: the lowest guide grade whose net
    # sale pays the grading cost and beats selling the card raw today.
    grades: list[dict[str, Any]] = []
    for (company, grade), quote in sorted(latest.items()):
        if company not in ("PSA", "GENERIC"):
            continue
        value = float(quote["value"])
        # A sold price for a grade wins over the guide for that grade here too.
        if grade == 10.0 and ten_sale:
            value = ten_sale["value"]
        elif grade == 9.0 and nine_sale:
            value = nine_sale["value"]
        net = net_sale(value, shipping=assumptions.ship_graded, assumptions=assumptions)
        profit = round(net - cost - raw_net, 2)
        grades.append(
            {
                "grade": grade,
                "company": company,
                "value": round(value, 2),
                "net": net,
                "profit": profit,
                "pays": profit >= 0,
            }
        )
    break_even = next((row["grade"] for row in grades if row["pays"]), None)

    expected_net = round(chance_of_ten * net_ten + (1 - chance_of_ten) * net_nine, 2)
    expected_profit = round(expected_net - cost - raw_net, 2)
    if expected_profit >= GRADE_MARGIN:
        verdict = "grade"
    elif expected_profit < 0:
        verdict = "sell_raw"
    else:
        verdict = "close_call"

    notes.append(_value_note(ten_sale, nine_sale, ten, nine))
    verified = _as_date(fee_row.get("verified_at"))
    if verified and (today - verified).days > STALE_DAYS:
        notes.append(
            f"the PSA {fee_row['tier']} fee was checked {(today - verified).days} days ago; "
            "confirm it before submitting"
        )

    return {
        "verdict": verdict,
        "chance_of_ten": chance_of_ten,
        "basis": basis,
        "refusals": refusals,
        "notes": notes,
        "raw": round(raw_value, 2),
        "raw_net": raw_net,
        "guide_ten": round(float(ten["value"]), 2) if ten is not None else None,
        "guide_nine": round(float(nine["value"]), 2) if nine is not None else None,
        "guide_ten_on": ten["observed_on"] if ten is not None else None,
        "guide_nine_on": nine["observed_on"] if nine is not None else None,
        "ten_value": round(float(ten_value), 2),
        "nine_value": round(float(nine_value), 2),
        "ten_source": _value_source(ten_sale, ten),
        "nine_source": _value_source(nine_sale, nine),
        "net_ten": net_ten,
        "net_nine": net_nine,
        "expected_net": expected_net,
        "expected_profit": expected_profit,
        "break_even_grade": break_even,
        "grades": grades,
        "fee": _round(float(fee_row["fee"])),
        "tier": fee_row["tier"],
        "fee_verified": fee_row.get("verified_at"),
        "ship_out": to_leg["amount"] if to_leg else None,
        "ship_return": back_leg["amount"] if back_leg else None,
        "postage_missing": postage_missing,
        "supplies": _round(assumptions.supplies),
        "cost": _round(cost),
        "margin": GRADE_MARGIN,
        "assumptions": assumptions.as_dict(),
    }


def _sale_value(
    sales: list[dict[str, Any]], company: str, grade: float
) -> dict[str, Any] | None:
    """The median of the USD sales for one company and grade, and what it rests on.

    Sales in another currency, or of another grade or company, are left out: a CGC 9.5 is
    not a PSA 9, and a euro price is not a dollar price. No sales means None, and the
    caller falls back to the guide.
    """
    rows = [
        sale
        for sale in sales
        if str(sale.get("grading_company") or "").upper() == company
        and sale.get("grade") is not None
        and float(sale["grade"]) == grade
        and str(sale.get("currency") or "").upper() == "USD"
        and float(sale.get("price") or 0) > 0
    ]
    if not rows:
        return None
    dates = sorted(str(sale.get("sold_on") or "")[:10] for sale in rows if sale.get("sold_on"))
    read = sorted(
        str(sale.get("imported_at") or "")[:10] for sale in rows if sale.get("imported_at")
    )
    sources = sorted({str(sale.get("source_id") or "") for sale in rows if sale.get("source_id")})
    return {
        "kind": "sale",
        "company": company,
        "grade": grade,
        "value": round(float(median_of([float(sale["price"]) for sale in rows])), 2),
        "count": len(rows),
        "from": dates[0] if dates else None,
        "to": dates[-1] if dates else None,
        "read_on": read[-1] if read else None,
        "source": (
            "CompsAPI (eBay sold listings)"
            if sources == ["compsapi"]
            else (", ".join(sources) or "graded_sale")
        ),
    }


def _value_source(sale: dict[str, Any] | None, quote: dict[str, Any] | None) -> dict[str, Any] | None:
    if sale is not None:
        return sale
    if quote is None:
        return None
    return {
        "kind": "guide",
        "grade": float(quote["grade"]),
        "value": round(float(quote["value"]), 2),
        "observed_on": quote.get("observed_on"),
        "source": (
            "PriceCharting guide (PSA 10)"
            if str(quote["grading_company"]) == "PSA"
            else "PriceCharting guide (any company)"
        ),
    }


def _value_basis(*sales: dict[str, Any] | None) -> str:
    used = sum(1 for sale in sales if sale is not None)
    return "sales" if used == len(sales) else "mixed" if used else "guide"


def _value_note(
    ten_sale: dict[str, Any] | None,
    nine_sale: dict[str, Any] | None,
    ten: dict[str, Any] | None,
    nine: dict[str, Any] | None,
) -> str:
    def phrase(sale: dict[str, Any] | None, quote: dict[str, Any] | None, value: float, label: str, guide_label: str) -> str:
        if sale is not None:
            count = sale["count"]
            return (
                f"the {label} value (${value:,.2f}) is the median of {count} "
                f"PSA {int(sale['grade'])} sale{'s' if count != 1 else ''} sold "
                f"{sale['from']} to {sale['to']} ({sale['source']})"
            )
        return (
            f"the {label} value (${value:,.2f}) is the {guide_label} read "
            f"{quote['observed_on']}, not a sale"
        )

    ten_text = phrase(ten_sale, ten, ten_sale["value"] if ten_sale else (float(ten["value"]) if ten else 0.0), "10", "PriceCharting guide value")
    nine_text = phrase(nine_sale, nine, nine_sale["value"] if nine_sale else (float(nine["value"]) if nine else 0.0), "9", "PriceCharting any-company guide value")
    tail = ""
    if ten_sale or nine_sale:
        tail = "; the verdict uses these numbers as they are, and no grade is filled in from the one beside it"
    return f"{ten_text}; {nine_text}{tail}"


def _as_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def compare(
    *,
    raw_price: float | None,
    raw_currency: str | None,
    sales: list[dict[str, Any]],
    fees: dict[str, list[dict[str, Any]]],
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS,
    today: date | None = None,
    quotes: list[dict[str, Any]] | None = None,
    postage: dict[str, dict[str, list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Every ladder this card can have, and a reason for each one it cannot.

    `fees` maps a company to its fee rows, newest first. One ladder per company: a CGC 9.5
    is not a PSA 9.5, so the companies are never averaged or ranked against each other.
    `postage` maps a company to its `to_grader` and `from_grader` rows.
    """
    today = today or date.today()
    refusals: list[str] = []
    ladders: list[dict[str, Any]] = []

    if raw_price is None or raw_price <= 0:
        refusals.append("no observed raw price, so there is nothing to set the slab against")
    elif raw_currency not in (None, "USD"):
        refusals.append(
            f"the raw price is in {raw_currency}; a break-even needs both sides in USD"
        )

    quotes = quotes or []
    # GENERIC is a price guide's column that names no company. It has no fee schedule and
    # never will, so it gets no ladder: its values are shown as guide values, not costs.
    companies = sorted(
        company
        for company in (
            {str(sale["grading_company"]) for sale in sales}
            | {str(quote["grading_company"]) for quote in quotes}
        )
        if company != "GENERIC"
    )
    for company in companies:
        rows = fees.get(company) or []
        if not rows:
            if company == "ACE":
                refusals.append(
                    "ACE bills in pounds, so its fee is not part of this USD ladder"
                )
            else:
                refusals.append(f"no {company} grading fee has been imported")
            continue
        if raw_price is None or raw_price <= 0 or raw_currency not in (None, "USD"):
            continue
        fee_row = pick_tier(rows, sales=[s for s in sales if s["grading_company"] == company])
        if fee_row is None:
            refusals.append(f"no {company} grading tier is open for this card")
            continue
        ladders.append(
            ladder(
                company=company,
                fee_row=fee_row,
                sales=[s for s in sales if s["grading_company"] == company],
                raw_price=float(raw_price),
                assumptions=assumptions,
                today=today,
                quotes=[q for q in quotes if q["grading_company"] == company],
                postage=(postage or {}).get(company) or {},
            )
        )

    if not sales and not quotes:
        refusals.append("no graded sale or grade value is stored for this card")

    return {
        "ladders": ladders,
        "refusals": refusals,
        "assumptions": assumptions.as_dict(),
    }


def pick_tier(
    rows: list[dict[str, Any]], *, sales: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The cheapest open single-card tier whose declared-value cap covers the top grade.

    A sold-out tier (`available = 0`) is skipped even when it is cheapest. Rows arrive
    newest first per tier; the first row per tier is its current schedule.

    When the top grade is worth more than every open single-card cap, the highest-cap
    single-card tier is used: choosing the cheapest fallback would price a $120,000 CGC
    card at Economy even though Economy only covers $1,000.
    """
    current: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("available") is not None and int(row["available"]) == 0:
            continue
        current.setdefault(str(row["tier"]), row)
    if not current:
        return None
    top_value = max((float(sale["price"]) for sale in sales), default=0.0)
    # A tier with a minimum order is not a price one card can pay: PSA Bulk needs 15
    # cards and CGC Bulk needs 25, and both are the cheapest tier on their page.
    single = [
        row
        for row in current.values()
        if row.get("min_cards") is None or int(row["min_cards"]) <= 1
    ]
    covering = [
        row
        for row in single
        if row.get("max_declared_value") is None
        or float(row["max_declared_value"]) >= top_value
    ]
    if covering:
        return min(covering, key=lambda row: float(row["fee"]))
    capped = [row for row in single if row.get("max_declared_value") is not None]
    if capped:
        return max(
            capped,
            key=lambda row: (float(row["max_declared_value"]), float(row["fee"])),
        )
    pool = single or list(current.values())
    return min(pool, key=lambda row: float(row["fee"]))
