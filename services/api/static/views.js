// Page templates. Each function returns an HTML string; app.js owns data loading,
// routing and behaviour. Every number below is a catalogue field, an observed price,
// or arithmetic on observed prices. Where there is no observation the page says so.

import * as S from "./store.js?v=20261219a";

const { esc, money, moneyIn, pct, num, compact } = S;

let uid = 0;

const heart = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20s-7.2-4.4-7.2-9.4A4.1 4.1 0 0 1 12 7.5a4.1 4.1 0 0 1 7.2 3.1C19.2 15.6 12 20 12 20Z"/></svg>`;
const arrow = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`;
const variantSuffix = (card) => (card?.variant && card.variant !== "normal"
  ? ` · ${S.variantLabel(card.variant)}`
  : "");

function artwork(card, large = false, cls = "") {
  const src = S.art(card, large);
  if (!src) return `<span class="${cls}" aria-hidden="true"></span>`;
  return `<img class="${cls}" loading="lazy" src="${esc(src)}" alt="${esc(card.name)} card" draggable="false">`;
}

export function watchButton(card) {
  const on = S.isWatched(card.card_key);
  return `<button class="ct__watch ${on ? "is-on" : ""}" data-watch="${esc(card.card_key)}"
    aria-label="${on ? "Remove" : "Add"} ${esc(card.name)} ${on ? "from" : "to"} watchlist" aria-pressed="${on}">${heart}</button>`;
}

// One button, three places: a card page, a catalogue tile and a search result. The short
// labels on a tile or a row are what make a collection of 50 cards possible without
// opening 50 pages.
export function ownButton(card, cls = "own-mini", offLabel = "+ Own", onLabel = "Owned") {
  const on = Boolean(card.owned);
  return `<button class="${cls} ${on ? "is-on" : ""}" data-own="${esc(card.card_key)}"
    data-owned="${on ? "1" : "0"}" data-own-off="${esc(offLabel)}" data-own-on="${esc(onLabel)}" data-name="${esc(card.name)}"
    aria-pressed="${on}" aria-label="${on ? "Remove" : "Add"} ${esc(card.name)} ${on ? "from" : "to"} my cards">${on ? onLabel : offLabel}</button>`;
}

const FORECAST_LABELS = { rise: "Predicted to rise", sink: "Predicted to sink", none: "No clear direction" };

// A short badge for the stored 90-day direction. Null means the model has no stored
// direction for this card (it was ineligible or its direction did not pass the gate),
// so the badge says so instead of guessing. The title carries the chance and data date.
function forecastBadge(card) {
  const direction = card?.forecast_direction || null;
  const label = direction ? FORECAST_LABELS[direction] || "No clear direction" : "No forecast";
  const tone = direction === "rise" ? "rise" : direction === "sink" ? "sink" : direction === "none" ? "none" : "missing";
  const chance = Number(card?.forecast_probability_rise);
  const chanceText = direction && Number.isFinite(chance) ? ` · ${(chance * 100).toFixed(1)}% chance of rise` : "";
  const when = direction && card?.forecast_asof ? ` · data ${card.forecast_asof}` : "";
  const detail = direction
    ? `90-day forecast: ${label}${chanceText}${when}.`
    : "No 90-day forecast is stored for this card.";
  return { label, tone, detail };
}

export function cardTile(card, { reveal = true, delay = 0, own = false } = {}) {
  const m = S.metrics(card);
  const forecast = forecastBadge(card);
  const href = `#/card/${encodeURIComponent(card.card_key)}`;
  return `<article class="ct ${reveal ? "reveal" : ""}" ${delay ? `data-delay="${delay}"` : ""}>
    <div class="ct__art">
      ${artwork(card, false)}
      <a class="ct__hit" href="${href}" aria-label="Open ${esc(card.name)}"></a>
      ${m.priced && m.prints90 !== null ? `<span class="ct__score"><b>${num(m.prints90)}</b> prints</span>` : ""}
      ${watchButton(card)}
      ${own ? ownButton(card, "ct__own", "Own", "Owned") : ""}
    </div>
    <a class="ct__body" href="${href}">
      <span class="ct__name">${esc(card.name)}</span>
      <span class="ct__set">${esc(S.setLine(card))}</span>
      <span class="ct__row">
        <span class="ct__price">${m.priced ? `${moneyIn(m.price, m.currency)}${m.measure === "guide" ? ` <span class="muted" style="font-size:11px">guide</span>` : ""}` : "No price yet"}</span>
        ${m.change30 === null ? "" : `<span class="ct__chg ${m.change30 >= 0 ? "pos" : "neg"}">${pct(m.change30)}</span>`}
      </span>
      <span class="ct__forecast forecast-pill is-${forecast.tone}" title="${esc(forecast.detail)}">${esc(forecast.label)}</span>
    </a>
  </article>`;
}

function head(eyebrow, title, sub, actions = "") {
  return `<div class="section-head reveal">
    <div class="section-head__text">
      <p class="eyebrow">${esc(eyebrow)}</p>
      <h2 class="section-title">${title}</h2>
      ${sub ? `<p class="section-sub">${sub}</p>` : ""}
    </div>
    ${actions ? `<div class="section-actions">${actions}</div>` : ""}
  </div>`;
}

function chart(values, { height = 260, color = "#a6b9ff" } = {}) {
  const id = `g${++uid}`;
  const width = 1000;
  const pad = 8;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const x = (i) => (i / Math.max(1, values.length - 1)) * width;
  const y = (v) => pad + (height - pad * 2) * (1 - (v - min) / span);
  const line = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(" ");
  const area = `${line} L${width} ${height} L0 ${height} Z`;
  const grid = [0.15, 0.38, 0.62, 0.85]
    .map((f) => `<line x1="0" y1="${(height * f).toFixed(1)}" x2="${width}" y2="${(height * f).toFixed(1)}" stroke="rgba(245,245,247,.06)" stroke-width="1"/>`)
    .join("");
  return `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="Price history">
    <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="${color}" stop-opacity=".30"/>
      <stop offset="70%" stop-color="${color}" stop-opacity=".04"/>
      <stop offset="100%" stop-color="${color}" stop-opacity="0"/>
    </linearGradient></defs>
    ${grid}
    <path d="${area}" fill="url(#${id})"/>
    <path d="${line}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
  </svg>`;
}

// ── not built ──────────────────────────────────────────────────────────────

// A page whose data does not exist says so. This is the replacement for the screens
// that used to be filled with generated numbers.
export function notBuilt(title, why, needs) {
  return `
  <div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">${esc(title)}</p>
      <h1 class="page-title">Not built yet.</h1>
      <p class="page-sub">${esc(why)}</p>
      <div class="page-meta"><span class="demo-note">No data ingested</span></div>
    </div>
    <div class="wrap">
      <div class="panel">
        <p class="tiny">${esc(needs)}</p>
        <a class="btn btn--ghost btn--sm" style="margin-top:16px" href="#/home">Back to the priced catalogue</a>
      </div>
    </div>
  </div>`;
}

// ── home ────────────────────────────────────────────────────────────────────

export function home(data) {
  const { cards, featured, summary, movers } = data;
  // `cards` is a selection (one artwork-bearing card per set) used for the hero and the
  // rails; `summary` is the size of the whole catalogue. The page must not present the
  // selection as the catalogue.
  const totalCards = summary?.counts?.all ?? cards.length;
  const totalPriced = summary?.counts?.priced ?? cards.filter((c) => Number(c.observed_price) > 0).length;
  // Counted by the API over the whole catalogue: these cards show a Cardmarket price in
  // EUR, and the hero states the number because the page lists them.
  const totalEur = summary?.counts?.priced_eur ?? 0;
  // Everything on this page comes from an observation. A card without one is still a
  // real catalogue entry, but it is not shown with a price, a change or a score.
  const priced = cards.filter((card) => Number(card.observed_price) > 0);
  const ranked = [...priced].sort((a, b) => (Number(b.change_90 ?? -1e9)) - (Number(a.change_90 ?? -1e9)));
  const moverRows = movers?.results || [];
  const picks = (moverRows.length ? moverRows : ranked).slice(0, 3);
  const feature = picks[0] || cards[0];
  const fm = S.metrics(feature);
  const gems = priced.filter((card) => Number(card.observed_price) < 30).slice(0, 8);
  // Counted over the whole catalogue by the API, not over the 139-card selection the
  // hero uses: a tile that says "55" must open a page that says 55.
  const bandFilters = [10, 25, 50, 100, 9999];
  const bands = bandFilters.map((ceiling) => {
    const filter = ceiling === 9999 ? "over100" : `under${ceiling}`;
    return {
      ceiling,
      filter,
      count: summary?.counts?.[filter] ?? null,
      label: ceiling === 9999 ? "$100 and up" : `Under $${ceiling}`,
    };
  });
  const lastObserved = priced
    .map((card) => card.observed_date)
    .filter(Boolean)
    .sort()
    .pop();

  return `
  <section class="hero">
    <div class="hero-noise"></div>
    <canvas class="hero-dust" id="dust" aria-hidden="true"></canvas>
    <div class="orbit">
      <div class="orbit-stage" id="orbit">
        ${featured.map((card) => `
          <a class="orbit-card" href="#/card/${encodeURIComponent(card.card_key)}">
            <span class="pcard">
              ${artwork(card, false, "pcard-art")}
              <span class="pcard-label">${esc(card.name)}</span>
            </span>
          </a>`).join("")}
      </div>
    </div>

    <div class="hero-copy">
      <p class="eyebrow eyebrow--accent"><span class="pulse"></span>Real prices only</p>
      <h1 class="hero-title">Pokémon card prices,<br><b>made clear.</b></h1>
      <p class="hero-sub">Real prices, clean charts, and a back-tested 90-day forecast.</p>
      <div class="hero-stats">
        <span class="hero-stat"><b>${num(totalCards)}</b> cards</span>
        <span class="hero-stat"><b>${num(totalPriced)}</b> USD prices</span>
        <span class="hero-stat"><b>${num(totalEur)}</b> EUR prices</span>
        <span class="hero-stat">Updated <b>${esc(lastObserved || "—")}</b></span>
      </div>
      <div class="hero-actions">
        <a class="btn btn--primary" href="#/opportunities">Browse cards ${arrow}</a>
        <a class="btn btn--ghost" href="#/forecast/rise">See forecast</a>
      </div>
    </div>
    <div class="scroll-cue"><span>Scroll</span><i></i></div>
  </section>

  <div class="wrap" style="padding-top:18px">
    <p class="demo-note" style="justify-content:center;width:100%;display:flex">
      ${num(summary?.counts?.priced_guide ?? 0)} guide values · ${num(totalEur)} EUR prices · no seeded prices · TCGplayer (TCGCSV), USD
    </p>
  </div>

  <section class="section" id="picks">
    <div class="wrap">
      ${head(
        "90-print movers",
        "Top movers",
        "Biggest 90-print gains across all priced cards.",
        `<a class="btn btn--link" href="#/opportunities">All cards ${arrow}</a>`
      )}
      <div class="picks-grid">
        <article class="pick-feature reveal">
          <a class="pick-feature__art" href="#/card/${encodeURIComponent(feature.card_key)}">
            ${artwork(feature, true)}
          </a>
          <div class="pick-feature__body">
            <p class="eyebrow eyebrow--accent">${pct(fm.change90)} · 90 prints</p>
            <a href="#/card/${encodeURIComponent(feature.card_key)}"><h3 class="pick-title">${esc(feature.name)}</h3></a>
            <div class="pick-meta">
              <span>${esc(feature.set_name || feature.set_id)}</span><span>·</span>
              <span>#${esc(feature.local_id)}</span>
              ${feature.rarity ? `<span>·</span><span>${esc(feature.rarity)}</span>` : ""}
            </div>
            <div class="pick-meta" style="font-size:15px">
              <b style="font-family:var(--display);font-size:22px;letter-spacing:-.02em">${moneyIn(fm.price, fm.currency)}</b>
              <span class="${fm.change30 === null ? "" : fm.change30 >= 0 ? "pos" : "neg"}">${pct(fm.change30)} / 30 prints</span>
            </div>
            <div class="score">
              <div class="score__text">
                <b>${num(fm.prints90)} prints in 90 days</b>
                <span>Observed ${esc(feature.observed_date || "—")} · ${esc(fm.currency)}</span>
              </div>
              ${watchButton(feature)}
            </div>
          </div>
        </article>

        <div>
          ${picks.slice(1).map((card) => {
            const m = S.metrics(card);
            return `<a class="pick-mini reveal" data-delay="1" href="#/card/${encodeURIComponent(card.card_key)}">
              <span class="pick-mini__art">${artwork(card, false)}</span>
              <span class="pick-mini__body">
                <span class="pick-mini__name">${esc(card.name)}</span>
                <span class="pick-mini__note">${m.change90 === null ? "No 90-print change yet" : `${pct(m.change90)} over 90 prints`}</span>
                <span class="pick-mini__row">
                  <b>${moneyIn(m.price, m.currency)}</b>
                  <span class="${m.change30 === null ? "" : m.change30 >= 0 ? "pos" : "neg"}">${pct(m.change30)}</span>
                  <span class="muted">${num(m.prints90)} prints</span>
                </span>
              </span>
            </a>`;
          }).join("")}
        </div>
      </div>
      ${movers?.rule?.text ? `<p class="demo-note" style="margin-top:14px">${esc(movers.rule.text)}</p>` : ""}
    </div>
  </section>

  <section class="section">
    <div class="wrap">
      ${head(
        "Under $30",
        "Real cards under $30.",
        "Priced under $30 in this selection.",
        `<div class="section-actions">
          <button class="rail-btn" data-rail="gems" data-dir="-1" aria-label="Scroll left"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg></button>
          <button class="rail-btn" data-rail="gems" data-dir="1" aria-label="Scroll right"><svg viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg></button>
        </div>`
      )}
      <div class="rail">
        <div class="rail-track" data-rail-track="gems">
          ${(gems.length ? gems : priced.slice(0, 8)).map((card) => cardTile(card)).join("")}
        </div>
      </div>
    </div>
  </section>

  <section class="section section--tight section--hair">
    <div class="wrap">
      ${head("By budget", "Shop by price.", "Cards grouped by the price they show.")}
      <div class="budget-grid">
        ${bands.map((tile, index) => `
          <a class="budget-tile reveal" data-delay="${index % 4}" href="#/opportunities/${tile.filter}">
            <span class="budget-tile__art">${artwork(priced[index] || feature, false)}</span>
            <span class="budget-tile__price">${tile.label}</span>
            <span class="budget-tile__meta">${tile.count === null ? "—" : `${num(tile.count)} cards`}</span>
          </a>`).join("")}
      </div>
    </div>
  </section>

  <section class="section section--tight section--alt">
    <div class="wrap">
      ${head("What is real", "Facts you can check.", "No guesses. Missing data says so.")}
      <div class="detail-grid">
        <div class="panel">
          <div class="panel__head"><h2 class="panel__title">Real data</h2><span class="live-note">Live</span></div>
          <ul class="why">
            <li><b>Catalogue.</b> ${num(totalCards)} cards, all listed.</li>
            <li><b>Prices.</b> ${num(totalPriced)} USD, ${num(totalEur)} EUR, ${num(summary?.counts?.priced_guide ?? 0)} guide values.</li>
            <li><b>History.</b> 1,033 days of daily prices since 2024-02-08.</li>
            <li><b>Forecast.</b> A 90-day rise or sink model, back-tested on unseen cards.</li>
            <li><b>Ask AI.</b> The local model reads stored rows. Every number in an answer is checked against them.</li>
          </ul>
        </div>
        <div class="panel">
          <div class="panel__head"><h2 class="panel__title">Not built</h2><span class="demo-note">Not shown</span></div>
          <ul class="why">
            <li><b>Scores.</b> No recommendation score.</li>
            <li><b>Graded values.</b> Real slab sales and guide values, each labelled.</li>
            <li><b>News and social.</b> Not connected, so not shown.</li>
          </ul>
        </div>
      </div>
    </div>
  </section>
  `;
}

// The filters and sorts the API understands. The page sends them by name and the
// server does the work, so "every card" means 30k rows, not the 60 in this window.
const CATALOGUE_FILTERS = [
  ["all", "Every card"],
  ["priced", "With a USD price"],
  ["priced_eur", "EUR only"],
  ["priced_eur_trend", "EUR trend only"],
  ["priced_guide", "Guide only"],
  ["unpriced", "No price yet"],
  ["up", "Up over 5%"],
  ["down", "Down over 5%"],
  ["under10", "Under $10"],
  ["under25", "Under $25"],
  ["under50", "Under $50"],
  ["under100", "Under $100"],
  ["over100", "$100 and up"],
];

// The toolbar shows the five broad filters; a price band opened from the home page's
// count tiles appears as the pressed chip so the page cannot look unfiltered.
const PRIMARY_FILTERS = new Set(["all", "priced", "priced_eur", "priced_guide", "unpriced", "up", "down"]);

// The one place that knows which filter names exist, so the router does not keep its
// own copy to drift from the chips it is routing.
export const isCatalogueFilter = (id) => CATALOGUE_FILTERS.some(([known]) => known === id);

export const catalogueFilterHref = (id) => (id === "all" ? "#/opportunities" : `#/opportunities/${id}`);

// The third word of each row is the phrase the header uses after "sorted by". It is
// kept apart from the label so a currency name can stay in capitals.
const CATALOGUE_ORDERS = [
  ["change", "90-print change", "90-print change"],
  ["price", "Price", "price"],
  ["eur", "Cardmarket price (EUR)", "Cardmarket price in EUR"],
  ["guide", "Guide value", "guide value"],
  ["newest", "Newest set", "newest set"],
  ["name", "Name", "name"],
];

export function catalogue(data, state) {
  const { results, total, counts, offset, limit, filter, order } = data;
  const all = counts.all;
  const priced = counts.priced;
  const pricedEur = counts.priced_eur || 0;
  const pricedEurTrend = counts.priced_eur_trend || 0;
  const pricedGuide = counts.priced_guide || 0;
  const unpriced = counts.unpriced || 0;
  const rows = results.map((card) => ({ card, m: S.metrics(card) }));
  const first = results.length ? offset + 1 : 0;
  const last = offset + results.length;
  const pages = Math.max(1, Math.ceil(total / limit));
  const page = Math.floor(offset / limit) + 1;
  const sortLabel = (CATALOGUE_ORDERS.find(([id]) => id === order) || CATALOGUE_ORDERS[0])[2];
  const filterLabel = (CATALOGUE_FILTERS.find(([id]) => id === filter) || CATALOGUE_FILTERS[0])[1];
  // A EUR-only filter has no USD change figure and no USD price to sort on, so those
  // two sorts are not offered there: the server orders those rows by the EUR price, and
  // the one price option is named for that currency.
  const eurOnly = filter === "priced_eur" || filter === "priced_eur_trend";
  // A guide-only card has no USD change and no USD price, so its one price sort is the
  // guide value the row shows.
  const guideOnly = filter === "priced_guide";
  const orders = eurOnly
    ? [
        ["eur", "Price (EUR)"],
        ...CATALOGUE_ORDERS.filter(([id]) => id === "newest" || id === "name"),
      ]
    : guideOnly
      ? [
          ["guide", "Guide value"],
          ...CATALOGUE_ORDERS.filter(([id]) => id === "newest" || id === "name"),
        ]
      : CATALOGUE_ORDERS;

  return `
  <div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">Catalogue</p>
      <h1 class="page-title">Every card, in one place.</h1>
      <p class="page-sub">${num(all)} cards, all listed. ${num(priced)} have a USD price, ${num(pricedEur)} show a EUR guide, ${num(pricedGuide)} show a guide value and ${num(unpriced)} have no price yet.</p>
      <div class="page-meta">
        <span class="demo-note">Showing ${num(first)}–${num(last)} of ${num(total)} · ${esc(filterLabel)} · sorted by ${esc(sortLabel)}</span>
        <span class="chip">Page ${num(page)} of ${num(pages)}</span>
      </div>
      <details class="note-fold" style="margin-top:14px">
        <summary>How prices and currencies work</summary>
        <div class="note-fold__body"><p class="tiny" style="margin:0">The whole imported catalogue: ${num(all)} cards across every set crawled so far (all English — it is the only language imported), ${num(priced)} of them with a TCGplayer price in USD. ${num(pricedEur)} more show a Cardmarket guide in EUR (${num(pricedEur - pricedEurTrend)} its average, ${num(pricedEurTrend)} its trend where it publishes no average) — kept out of the USD totals, price bands and changes, because euros and dollars are not added. The price bands count the price each row shows: the USD price, or the guide value where that is the price. ${num(pricedGuide)} have no marketplace price in either currency, so they show PriceCharting's ungraded value for their own printing, marked as a guide. ${num(unpriced)} have no price at all, and they keep their place in the list and say so.</p></div>
      </details>
    </div>

    <div class="wrap">
      <div class="toolbar">
        <div class="toolbar__group">
          ${CATALOGUE_FILTERS
            .filter(([id]) => PRIMARY_FILTERS.has(id) || id === filter)
            .map(([id, label]) => `<button class="chip ${filter === id ? "is-on" : ""}" data-cat-filter="${id}">${label}</button>`)
            .join("")}
        </div>
        <div class="toolbar__group">
          <span class="chip">
            <select id="cat-order" aria-label="Sort by">
              ${orders.map(([id, label]) => `<option value="${id}" ${order === id ? "selected" : ""}>${label}</option>`).join("")}
            </select>
          </span>
          <span class="view-toggle">
            <button data-view="grid" class="${state.oppView === "grid" ? "is-on" : ""}">Cards</button>
            <button data-view="table" class="${state.oppView === "table" ? "is-on" : ""}">Table</button>
          </span>
        </div>
      </div>

      ${rows.length
        ? state.oppView === "table"
          ? tableView(rows)
          : `<div class="grid-cards">${rows.map(({ card }, i) => cardTile(card, { delay: i % 4, own: true })).join("")}</div>`
        : `<p class="empty">No card matches this filter.</p>`}

      <div class="pager-nav">
        <button class="btn btn--ghost btn--sm" data-cat-page="prev" ${page <= 1 ? "disabled" : ""}>Previous</button>
        <span class="tiny">${num(first)}–${num(last)} of ${num(total)}</span>
        <button class="btn btn--ghost btn--sm" data-cat-page="next" ${page >= pages ? "disabled" : ""}>Next</button>
      </div>
    </div>
  </div>`;
}

// The catalogue-wide "what to grade" list. Ranked by expected profit at PSA: the chance
// of a 10 times what you keep at grade 10, plus the rest times what you keep at grade 9,
// minus the grading fee, postage, supplies and what you keep selling raw today. It is
// the same arithmetic the My cards page prints for a card you own. A card with no
// observed chance of a 10 is not priced on the 30% assumption: it sits in a second table
// and says why.
const WORTH_RAW_FILTERS = [
  [0, "Any price"],
  [5, "Under $5"],
  [10, "Under $10"],
  [25, "Under $25"],
  [50, "Under $50"],
  [100, "Under $100"],
];

export function gradingRanking(data, days = 30, maxRaw = null) {
  const rows = data?.results || [];
  const unranked = data?.unranked || [];
  const total = Number(data?.total ?? rows.length);
  const unrankedTotal = Number(data?.unranked_total ?? unranked.length);
  const rule = data?.rule || {};
  const excluded = Number(rule.excluded_stale || 0);
  const both = Number(rule.cards_with_both_numbers ?? 0);
  const verdicts = rule.verdicts || {};
  const chanceCounts = rule.chance || {};
  const postage = data?.postage || {};
  const postageMissing = Boolean(rule.postage_missing);
  const feeInfo = data?.fee || {};
  const assumptions = data?.assumptions || {};
  const samplePlan = rows[0]?.plan || {};
  const margin = samplePlan.margin ?? 10;
  const sellPct = (Number(assumptions.sell_fee_pct || 0.1325) * 100).toFixed(2);
  const sellFixed = money(assumptions.sell_fee_fixed ?? 0.3);
  const shipGraded = money(assumptions.ship_graded ?? 8);
  const shipRaw = money(assumptions.ship_raw ?? 5);
  const supplies = money(assumptions.supplies ?? 1.5);
  // The rule the server actually ran, not the one this page asked for: the count beside
  // it is the server's, so a page and its rows cannot describe two different filters.
  const ruleText = rule.text
    || "Rule: a card is ranked only when its raw price is close in date to the guide value.";
  const RULES = (rule.choices && rule.choices.length ? rule.choices : [7, 30, 90, 365])
    .map((value) => [value, value === 365 ? "1 year" : `${value} days`])
    .concat([[0, "Any age"]]);
  const VERDICT = (name) => VERDICTS[name] || VERDICTS.no_data;
  const rawCap = Number(data?.rule?.max_raw ?? maxRaw ?? 0) || 0;
  const pricePhrase = rawCap ? ` with a raw price under ${money(rawCap)}` : "";
  const subLead = rawCap
    ? `${num(total)} cards${pricePhrase} are ranked`
    : `${num(total)} cards ranked`;
  const unrankedNote = unrankedTotal ? ` ${num(unrankedTotal)} more wait below with no profit estimate.` : "";
  const ruleSummary = rawCap
    ? `<b>${esc(ruleText)}</b> ${num(total)} card${total === 1 ? "" : "s"}${pricePhrase} ${total === 1 ? "is" : "are"} ranked${unrankedTotal ? `, and ${num(unrankedTotal)} more wait below` : ""}.`
    : `<b>${esc(ruleText)}</b> ${num(total)} of the ${num(both)} cards that have both numbers are ranked; ${num(rule.eligible ?? (total + unrankedTotal))} pass the value rules.`;
  return `
  <div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">What to grade</p>
      <h1 class="page-title">Which cards are worth grading.</h1>
      <p class="page-sub">${subLead} by expected profit after PSA fees, postage and the chance of a 10.${unrankedNote}</p>
      <div class="page-meta">
        <span class="demo-note">${data?.basis && data.basis !== "guide" ? "Guide values and stored sales" : "Guide values, not sales"}</span>
        <span class="chip">${num(verdicts.grade || 0)} grade it · ${num(verdicts.close_call || 0)} close call · ${num(verdicts.sell_raw || 0)} sell raw</span>
      </div>
    </div>

    <div class="wrap">
      <div class="toolbar">
        <div class="toolbar__group">
          <span class="tiny" style="align-self:center;margin-right:4px">Raw price age limit</span>
          ${RULES.map(([value, label]) => `<button class="chip ${Number(days) === value ? "is-on" : ""}" data-worth-days="${value}">${label}</button>`).join("")}
        </div>
        <div class="toolbar__group">
          <span class="tiny" style="align-self:center;margin-right:4px">Raw card price</span>
          ${WORTH_RAW_FILTERS.map(([value, label]) => `<button class="chip ${rawCap === value ? "is-on" : ""}" data-worth-raw="${value}" aria-pressed="${rawCap === value}">${label}</button>`).join("")}
        </div>
      </div>

      <div class="panel">
        ${postageBox(postage.company || "PSA", postage.to_grader || null, "grading", postageMissing)}
        <details class="note-fold" style="margin-top:0"><summary>How the ranking works</summary><div class="note-fold__body">
        <p class="tiny" style="margin-top:0">${ruleSummary} ${excluded ? `${num(excluded)} card${excluded === 1 ? "" : "s"} are left out because the raw price is older than that — an old price against a current guide value would rank a card for the age of its data, not for its profit.` : "No card is left out by this rule."}</p>
        ${Number(rule.excluded_other_printing || 0) ? `<p class="tiny"><b>${num(rule.excluded_other_printing)} card${Number(rule.excluded_other_printing) === 1 ? " is" : "s are"} left out because the raw price is lower than the same card's unlimited printing.</b> A 1st edition card costs more than its unlimited printing, so a lower price belongs to the other printing: Base Set Charizard's 1st edition row carries $350 while its unlimited copy carries $961. That price is still stored and still shown on the card page, and the page there says why the plan does not use it.</p>` : ""}
        ${Number(rule.excluded_suspect || 0) ? `<p class="tiny"><b>${num(rule.excluded_suspect)} card${Number(rule.excluded_suspect) === 1 ? "" : "s"} are left out because their PSA 10 guide value is more than ${num(rule.suspect_ratio || 20)}\u00d7 their own grade 9 value.</b> A gap that size is a bad value at the source, not a market: PriceCharting's page for Garchomp 97 lists a PSA 10 at $900,000 beside a grade 9 at $5,650. The value is still stored, and the card page still quotes it.</p>` : ""}
        ${Number(rule.excluded_implausible || 0) ? `<p class="tiny"><b>${num(rule.excluded_implausible)} card${Number(rule.excluded_implausible) === 1 ? " is" : "s are"} left out because the grade 9 guide value is more than ${num(rule.implausible_ratio || 100)}\u00d7 the raw price.</b> A grade 9 copy is close to the raw card in condition, so a grade 9 guide value a hundred times the raw price is a bad value at the source, not a grade premium: PriceCharting lists Rare Candy (Sun & Moon 129) at $29,281 for a grade 9 and $35,137 for a PSA 10 against a $0.29 raw price. The two grades look normal next to each other, so the rule above cannot see it. The values stay stored, and the card page still quotes them.</p>` : ""}
        <p class="tiny"><b>How the rank is worked out.</b> Expected proceeds = chance of a 10 × the grade-10 value + (1 − chance) × the grade-9 value, each after the sale fee (${sellPct}% + ${sellFixed}) and ${shipGraded} postage on a slab. Expected profit = expected proceeds − the PSA fee − postage to PSA − return postage − ${supplies} supplies − what you keep from selling the card raw today (after the sale fee and ${shipRaw} postage). <b>Grade it</b> means the expected profit is at least ${money(margin)}; <b>Sell it raw</b> means it is below zero; anything between is a <b>close call</b>. Postage starts as an automatic estimate (${money(postage.to_grader?.amount ?? 9.5)} to PSA, plus the return rate or a default estimate); change it in the box above only if you know your own cost.${postageMissing ? " <b>Postage to PSA is not set, so every expected profit leaves it out and reads a little too high.</b> Set it in the box above to include it." : ""}</p>
        <p class="tiny"><b>Where the chance of a 10 comes from.</b> Each row uses the card's own PSA 10 share when its population has been read (the card's 10 count over every copy of that card PSA graded, through CompsAPI), otherwise its set's share (the set's PSA 10 count over every copy PSA graded, published by CardTrack). ${num(chanceCounts.card_rows || 0)} row${Number(chanceCounts.card_rows) === 1 ? " uses" : "s use"} the card's own rate and ${num(chanceCounts.set_rows || 0)} use the set's. Either share describes the copies people sent in, not the odds that your copy grades 10. A card with neither rate is not ranked and is listed below.</p>
        <p class="tiny"><b>These are guide values, not sales.</b> Grade values are PriceCharting's published values, or a median of stored sold slab prices where the card has them (the row says which). The raw price is the last marketplace value this archive stored for the card's own printing, quoted in USD, or its ungraded guide value where that marketplace price belongs to another printing. A high expected profit rests on the guide value being right: it is not proof anyone paid it.${feeInfo.verified_at ? ` PSA fees last checked ${esc(feeInfo.verified_at)}${feeInfo.stale ? " — that schedule is stale, confirm the fee before submitting" : ""}.` : ""}</p>
        </div></details>
        ${rows.length ? `
          <div class="rtable-wrap" style="margin-top:12px">
            <table class="rtable">
              <thead><tr>
                <th>Card</th>
                <th class="num">Raw price</th>
                <th class="num">PSA 10</th>
                <th class="num">Grade 9</th>
                <th class="num">Chance of 10</th>
                <th class="num">Cost to grade</th>
                <th class="num">Expected profit</th>
                <th>Verdict</th>
              </tr></thead>
              <tbody>
                ${rows.map((row) => {
                  const plan = row.plan || {};
                  const verdict = VERDICT(plan.verdict || row.verdict);
                  const ch = row.chance || {};
                  const chRate = ch.rate === null || ch.rate === undefined ? null : Number(ch.rate);
                  const chWhy = ch.basis === "card"
                    ? `card's own rate · PSA population, read ${esc(ch.observed_on || "—")}`
                    : `set rate · ${esc(ch.source || "CardTrack")}, as of ${esc(ch.observed_on || "—")}`;
                  const chTitle = ch.ten_count !== null && ch.ten_count !== undefined
                    ? `${num(ch.ten_count)} of ${num(ch.graded_total)} submitted copies graded 10`
                    : "";
                  const profit = Number(plan.expected_profit ?? row.expected_profit ?? 0);
                  return `<tr data-href="#/card/${encodeURIComponent(row.card_key)}">
                    <td><span class="name-cell">${artwork(row, false)}<span><b>${esc(row.name)}</b><span>${esc(row.set_name || row.set_id)} · ${esc(row.local_id)}${row.rarity ? ` · ${esc(row.rarity)}` : ""}${variantSuffix(row)}</span></span></span></td>
                    <td class="num">${moneyIn(row.raw, "USD")}<br><span class="muted">${row.raw_basis === "guide_ungraded" ? `guide, ungraded · read ${esc(row.raw_on)}` : `${row.raw_on ? `observed ${esc(row.raw_on)}` : ""}${row.raw_age_days === null || row.raw_age_days === undefined ? "" : `, ${num(row.raw_age_days)} day${Number(row.raw_age_days) === 1 ? "" : "s"} before the guide read`}`}</span></td>
                    ${valueCell(plan.ten_value ?? row.psa10, plan.ten_source, plan.guide_ten, "PSA 10")}
                    ${valueCell(plan.nine_value, plan.nine_source, plan.guide_nine, "Grade 9")}
                    <td class="num"${chTitle ? ` title="${esc(chTitle)}"` : ""}>${chRate === null ? "—" : `${(chRate * 100).toFixed(1)}%`}<br><span class="muted" style="font-size:11px">${chWhy}</span></td>
                    <td class="num">${money(plan.cost)}<br><span class="muted" style="font-size:11px">${costParts(plan)}</span></td>
                    <td class="num ${profit >= 0 ? "pos" : "neg"}"><b>${profit >= 0 ? "+" : "−"}${money(Math.abs(profit))}</b></td>
                    <td><span class="${verdict.cls}"><b>${verdict.label}</b></span></td>
                  </tr>`;
                }).join(" ")}
              </tbody>
            </table>
          </div>
          <p class="tiny" style="margin-top:10px">Showing ${num(rows.length)} of ${num(total)} ranked cards${pricePhrase}, highest expected profit first. Cards missing a raw price, guide value or chance of a 10 are not ranked.</p>
        ` : rawCap ? `
          <p class="empty" style="margin-top:12px">No ranked card has a raw price under ${money(rawCap)} with this raw price age limit. Try a larger price or Any age.</p>
        ` : `
          <p class="empty" style="margin-top:12px">No card has a raw price, a PSA 10 value, a grade 9 value and a current PSA fee yet, so there is nothing to rank. Run <code>scripts/fetch_graded_quotes.py --limit 200</code> to read more grade values.</p>
        `}
      </div>

      ${unrankedTotal ? `
        <div class="panel" style="margin-top:14px">
          <div class="panel__head"><h2 class="panel__title">Not ranked: a missing input (${num(unrankedTotal)})</h2></div>
          <p class="tiny" style="margin-top:0">${num(unrankedTotal)} card${unrankedTotal === 1 ? "" : "s"}${pricePhrase} passed the value rules but ${unrankedTotal === 1 ? "is" : "are"} missing an input, usually a chance of a 10. ${unrankedTotal === 1 ? "It is" : "They are"} listed without a profit estimate. Open a card for the full plan.</p>
          <div class="rtable-wrap">
            <table class="rtable">
              <thead><tr>
                <th>Card</th>
                <th class="num">Raw price</th>
                <th class="num">PSA 10 guide</th>
                <th class="num">Gap ÷ raw</th>
                <th>Why it is not ranked</th>
              </tr></thead>
              <tbody>
                ${unranked.map((row) => `<tr data-href="#/card/${encodeURIComponent(row.card_key)}">
                  <td><span class="name-cell">${artwork(row, false)}<span><b>${esc(row.name)}</b><span>${esc(row.set_name || row.set_id)} · ${esc(row.local_id)}${row.rarity ? ` · ${esc(row.rarity)}` : ""}${variantSuffix(row)}</span></span></span></td>
                  <td class="num">${moneyIn(row.raw, "USD")}${row.raw_on ? `<br><span class="muted" style="font-size:11px">${row.raw_basis === "guide_ungraded" ? "guide, ungraded · read" : "observed"} ${esc(row.raw_on)}</span>` : ""}</td>
                  <td class="num">${moneyIn(row.psa10, "USD")}${row.quote_on ? `<br><span class="muted" style="font-size:11px">guide, read ${esc(row.quote_on)}</span>` : ""}</td>
                  <td class="num">${row.gap_pct === null || row.gap_pct === undefined ? "—" : `${Number(row.gap_pct).toFixed(0)}%`}</td>
                  <td><span class="muted">${esc(row.missing || "no observed chance of a PSA 10 is stored")}</span></td>
                </tr>`).join(" ")}
              </tbody>
            </table>
          </div>
          <p class="tiny" style="margin-top:10px">Showing ${num(unranked.length)} of ${num(unrankedTotal)}, largest gap first.</p>
        </div>
      ` : ""}
    </div>
  </div>`;
}

// Your cards. One row per card, one verdict per row, and the chance of a 10 printed at
// the top because every expected number moves with it.
const VERDICTS = {
  grade: { label: "Grade it", cls: "pos" },
  sell_raw: { label: "Sell it raw", cls: "neg" },
  close_call: { label: "Close call", cls: "" },
  no_data: { label: "No data", cls: "muted" },
};

// Postage to the grader has no published chart: it is your carrier, your box and your
// label, so the page asks you for the figure instead of pointing at a script. While the leg
// is missing, every verdict that pays to grade leaves it out, and the sentence says that
// beside the box. `missing` says whether a verdict on this page actually leaves it out.
// The companies a card's ladders need a postage figure for, in the order they are drawn.
function missingPostageFor(grading) {
  return [...new Set(
    (grading.ladders || [])
      .filter((lad) => (lad.postage_missing || []).includes("to_grader"))
      .map((lad) => lad.company),
  )];
}

function postageBox(company, leg, where, missing) {
  const basis = leg ? (leg.basis || leg.source_kind || "estimate") : null;
  const sourceText = basis === "user"
    ? `your figure, set ${esc(leg.set_on)}`
    : basis === "estimate"
      ? `default estimate, checked ${esc(leg.set_on)} — change it only if you know your own cost`
      : `published rate, read ${esc(leg.set_on)}`;
  const sentence = leg
    ? `<b>Postage to ${esc(company)}: ${money(leg.amount)}</b> · ${sourceText}.`
    : missing
      ? `<b>Postage to ${esc(company)} is not set.</b> Profit leaves it out and reads high.`
      : `<b>Postage to ${esc(company)} is not set.</b>`;
  return `
    <div style="margin-top:${where === "card" ? "14px" : "0"};padding-bottom:12px;border-bottom:1px solid var(--line);margin-bottom:12px">
      <p class="tiny" style="margin:0">${sentence}</p>
      <div style="display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap">
        <span class="tiny">$</span>
        <input data-postage-input="${esc(company)}" type="number" min="0" step="0.01" value="${leg ? leg.amount : ""}" placeholder="9.50" aria-label="What you pay to ship one card to the grader, in dollars" style="width:86px;height:28px;background:transparent;border:1px solid var(--line);border-radius:6px;color:inherit;padding:0 8px">
        <button class="chip" data-postage-set="${esc(company)}">${leg ? "Change it" : "Save it"}</button>
        <span class="tiny">postage to the grader, per card</span>
      </div>
    </div>`;
}

const COLLECTION_SORTS = [
  ["added", "Recently added"],
  ["name", "Name (A–Z)"],
  ["raw_desc", "Raw value: high to low"],
  ["raw_asc", "Raw value: low to high"],
  ["profit_desc", "Expected profit: high to low"],
  ["profit_asc", "Expected profit: low to high"],
  ["chance_desc", "Chance of 10: high to low"],
  ["ten_desc", "PSA 10 value: high to low"],
  ["cost_asc", "Cost to grade: low to high"],
  ["breakeven_asc", "Easiest to break even"],
  ["verdict", "Verdict: Grade it first"],
];

const COLLECTION_FILTERS = [
  ["all", "All"],
  ["grade", "Grade it"],
  ["sell_raw", "Sell raw"],
  ["close_call", "Close call"],
  ["no_data", "No data"],
];

const COLLECTION_VERDICT_ORDER = { grade: 0, close_call: 1, sell_raw: 2, no_data: 3 };

const collectionNumber = (value) => {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
};

const compareCollectionNumbers = (a, b, direction = 1) => {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return (a - b) * direction;
};

const collectionRate = (row) => collectionNumber(row.chance?.rate ?? row.plan?.chance_of_ten);

const collectionVerdict = (row) => {
  const key = row.plan?.verdict;
  return VERDICTS[key] ? key : "no_data";
};

const collectionSortRows = (rows, sort) => {
  const indexed = rows.map((row, index) => ({ row, index }));
  const byNumber = (selector, direction) => (a, b) =>
    compareCollectionNumbers(selector(a.row), selector(b.row), direction);
  let compare = null;
  if (sort === "name") {
    compare = (a, b) => String(a.row.name || "").localeCompare(String(b.row.name || ""), undefined, { sensitivity: "base" })
      || String(a.row.set_name || a.row.set_id || "").localeCompare(String(b.row.set_name || b.row.set_id || ""), undefined, { sensitivity: "base" })
      || String(a.row.local_id || "").localeCompare(String(b.row.local_id || ""), undefined, { numeric: true });
  } else if (sort === "raw_desc") compare = byNumber((row) => collectionNumber(row.raw), -1);
  else if (sort === "raw_asc") compare = byNumber((row) => collectionNumber(row.raw), 1);
  else if (sort === "profit_desc") compare = byNumber((row) => collectionNumber(row.plan?.expected_profit), -1);
  else if (sort === "profit_asc") compare = byNumber((row) => collectionNumber(row.plan?.expected_profit), 1);
  else if (sort === "chance_desc") compare = byNumber(collectionRate, -1);
  else if (sort === "ten_desc") compare = byNumber((row) => collectionNumber(row.plan?.ten_value), -1);
  else if (sort === "cost_asc") compare = byNumber((row) => collectionNumber(row.plan?.cost), 1);
  else if (sort === "breakeven_asc") compare = byNumber((row) => collectionNumber(row.plan?.break_even_grade), 1);
  else if (sort === "verdict") {
    compare = (a, b) => (COLLECTION_VERDICT_ORDER[collectionVerdict(a.row)] - COLLECTION_VERDICT_ORDER[collectionVerdict(b.row)])
      || compareCollectionNumbers(collectionNumber(a.row.plan?.expected_profit), collectionNumber(b.row.plan?.expected_profit), -1);
  }
  if (!compare) return rows.slice();
  return indexed.sort((a, b) => compare(a, b) || a.index - b.index).map((item) => item.row);
};

function collectionCard(row) {
  const plan = row.plan || {};
  const verdict = VERDICTS[collectionVerdict(row)];
  const ch = row.chance || {};
  const chRate = ch.rate ?? plan.chance_of_ten ?? null;
  const href = `#/card/${encodeURIComponent(row.card_key)}`;
  const hasProfit = plan.expected_profit !== null && plan.expected_profit !== undefined;
  const profit = hasProfit
    ? `${plan.expected_profit >= 0 ? "+" : "−"}${money(Math.abs(plan.expected_profit))}`
    : "—";
  const profitCls = hasProfit ? (plan.expected_profit >= 0 ? "pos" : "neg") : "";
  const breakEven = plan.break_even_grade === null || plan.break_even_grade === undefined
    ? "none"
    : `Grade ${num(plan.break_even_grade)}`;
  return `<article class="collection-card">
    <div class="collection-card__art">
      ${artwork(row, false)}
      <a class="ct__hit" href="${href}" aria-label="Open ${esc(row.name)}"></a>
      <span class="collection-card__verdict ${verdict.cls}"><b>${verdict.label}</b></span>
    </div>
    <div class="collection-card__body">
      <a class="collection-card__name" href="${href}">${esc(row.name)}</a>
      <span class="collection-card__meta">${esc(row.set_name || row.set_id)} · ${esc(row.local_id)}${row.rarity ? ` · ${esc(row.rarity)}` : ""}${variantSuffix(row)}</span>
    </div>
    <dl class="collection-card__stats">
      <div><dt>Raw</dt><dd>${money(row.raw)}</dd></div>
      <div><dt>PSA 10</dt><dd>${money(plan.ten_value)}</dd></div>
      <div><dt>Chance of 10</dt><dd>${chRate === null || chRate === undefined ? "—" : `${(Number(chRate) * 100).toFixed(1)}%`}</dd></div>
      <div><dt>Cost to grade</dt><dd>${money(plan.cost)}</dd></div>
      <div><dt>Expected profit</dt><dd class="${profitCls}">${profit}</dd></div>
      <div><dt>Break-even</dt><dd>${breakEven}</dd></div>
    </dl>
    <button class="chip collection-card__remove" type="button" data-own="${esc(row.card_key)}" data-owned="1" data-name="${esc(row.name)}" aria-label="Remove ${esc(row.name)} from my cards">Remove</button>
  </article>`;
}

export function collectionPage(data, chance = null, view = {}) {
  const allRows = data?.results || [];
  const sort = COLLECTION_SORTS.some(([id]) => id === view.sort) ? view.sort : "added";
  const filter = COLLECTION_FILTERS.some(([id]) => id === view.filter) ? view.filter : "all";
  const layout = view.view === "cards" ? "cards" : "table";
  const rows = collectionSortRows(
    filter === "all" ? allRows : allRows.filter((row) => collectionVerdict(row) === filter),
    sort,
  );
  const totals = data?.totals || {};
  // null = every row uses the observed rate of its own set; a number = the owner's figure
  // for every row. The two are different claims, so the page names which one it is using.
  const overridePct = chance === null || chance === undefined
    ? null
    : Math.round(Number(data?.chance_of_ten ?? chance) * 100);
  const chancePct = overridePct;
  const CHOICES = [10, 20, 30, 40, 50];
  const observed = allRows.filter((row) => row.chance?.basis === "set").length;
  const own = allRows.filter((row) => row.chance?.basis === "card").length;
  const assumed = allRows.filter((row) => row.chance?.basis === "assumption").length;
  const dated = allRows.map((row) => row.chance?.observed_on).filter(Boolean).sort().pop();
  const missingPostage = allRows.some((row) =>
    (row.plan?.postage_missing || []).includes("to_grader"),
  );
  const filterLabel = (COLLECTION_FILTERS.find(([id]) => id === filter) || COLLECTION_FILTERS[0])[1];
  const sortLabel = (COLLECTION_SORTS.find(([id]) => id === sort) || COLLECTION_SORTS[0])[1];
  return `
  <div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">My cards</p>
      <h1 class="page-title">My cards.</h1>
      <p class="page-sub">Cards you own, with a grading plan for each. Press <b>I own this</b> on any card page to add one.</p>
      <div class="page-meta">
        <span class="chip">${num(data?.total ?? allRows.length)} card${(data?.total ?? allRows.length) === 1 ? "" : "s"}</span>
        <span class="chip">Raw value ${money(totals.raw)}</span>
        <span class="chip">Expected profit after grading ${Number(totals.expected_profit || 0) < 0 ? "−" : ""}${money(Math.abs(Number(totals.expected_profit || 0)))}</span>
        <span class="demo-note">Saved in the local database · backup copy after every change</span>
        <span class="demo-note" aria-live="polite">Showing ${num(rows.length)} of ${num(allRows.length)} · ${esc(filterLabel)} · sorted by ${esc(sortLabel)}</span>
      </div>
    </div>

    <div class="wrap">
      <div class="toolbar">
        <div class="toolbar__group">
          <span class="tiny" style="align-self:center;margin-right:4px">Chance of a 10</span>
          <a class="chip ${overridePct === null ? "is-on" : ""}" href="#/collection">PSA data</a>
          ${CHOICES.map((value) => `<a class="chip ${overridePct === value ? "is-on" : ""}" href="#/collection/${value}">${value}%</a>`).join("")}
          <input id="chance-input" type="number" min="1" max="99" step="1" value="${overridePct ?? ""}" placeholder="auto" aria-label="Your own chance of a PSA 10, percent" style="width:66px;height:28px;margin-left:6px;background:transparent;border:1px solid var(--line);border-radius:6px;color:inherit;padding:0 8px">
          <button class="chip" data-chance-set>Use</button>
        </div>
        <div class="toolbar__group">
          <a class="btn btn--ghost btn--sm" href="/api/v1/holdings/backup" download aria-label="Download backup file of my cards">Download backup</a>
          <button class="btn btn--ghost btn--sm" type="button" data-backup-upload aria-label="Upload a collection backup file">Upload backup</button>
          <input id="backup-file" type="file" accept=".json,application/json" hidden>
        </div>
      </div>

      <div class="toolbar collection-toolbar">
        <div class="toolbar__group" role="group" aria-label="Filter my cards">
          <span class="tiny" style="align-self:center;margin-right:4px">Show</span>
          ${COLLECTION_FILTERS.map(([id, label]) => {
            const count = id === "all" ? allRows.length : Number(totals[id] || 0);
            return `<button class="chip ${filter === id ? "is-on" : ""}" type="button" data-collection-filter="${id}" aria-pressed="${filter === id}">${label} · ${num(count)}</button>`;
          }).join("")}
        </div>
        <div class="toolbar__group">
          <span class="chip">
            <select id="collection-sort" aria-label="Sort my cards">
              ${COLLECTION_SORTS.map(([id, label]) => `<option value="${id}" ${sort === id ? "selected" : ""}>${label}</option>`).join("")}
            </select>
          </span>
          <span class="view-toggle" role="group" aria-label="My cards view">
            <button type="button" data-collection-view="table" class="${layout === "table" ? "is-on" : ""}" aria-pressed="${layout === "table"}">Table</button>
            <button type="button" data-collection-view="cards" class="${layout === "cards" ? "is-on" : ""}" aria-pressed="${layout === "cards"}">Cards</button>
          </span>
        </div>
      </div>

      <div class="panel">
        ${postageBox(data?.postage?.company || "PSA", data?.postage?.to_grader || null, "collection", missingPostage)}
        ${allRows.length ? (
          rows.length ? `
          ${layout === "cards" ? `<div class="collection-grid">${rows.map(collectionCard).join("")}</div>` : `
          <div class="rtable-wrap">
            <table class="rtable">
              <thead><tr>
                <th>Card</th>
                <th class="num">Raw</th>
                <th class="num">PSA 10</th>
                <th class="num">Grade 9</th>
                <th class="num">Chance of 10</th>
                <th class="num">Cost to grade</th>
                <th class="num">Net if 10</th>
                <th class="num">Net if 9</th>
                <th class="num">Expected</th>
                <th class="num">Break-even</th>
                <th>Verdict</th>
                <th></th>
              </tr></thead>
              <tbody>
                ${rows.map((row) => {
                  const plan = row.plan || {};
                  const verdict = VERDICTS[plan.verdict] || VERDICTS.no_data;
                  const why = (plan.refusals && plan.refusals[0]) || (plan.notes && plan.notes.find((n) => n.startsWith("your outbound"))) || "";
                  const ch = row.chance || {};
                  const chRate = ch.rate ?? plan.chance_of_ten ?? null;
                  const chLabel = ch.basis === "yours" ? "your figure" : ch.basis === "card" ? "card rate" : ch.basis === "set" ? "set rate" : "assumed";
                  return `<tr>
                    <td><span class="name-cell">${artwork(row, false)}<span><a href="#/card/${encodeURIComponent(row.card_key)}"><b>${esc(row.name)}</b></a><span>${esc(row.set_name || row.set_id)} · ${esc(row.local_id)}${row.rarity ? ` · ${esc(row.rarity)}` : ""}${variantSuffix(row)}</span></span></span></td>
                    <td class="num">${money(row.raw)}${row.raw_guide ? `<br><span class="muted" style="font-size:11px">guide, ungraded · read ${esc(row.raw_guide.observed_on)}</span>` : ""}</td>
                    ${valueCell(plan.ten_value, plan.ten_source, plan.guide_ten, "PSA 10")}
                    ${valueCell(plan.nine_value, plan.nine_source, plan.guide_nine, "Grade 9")}
                    <td class="num">${chRate === null ? "—" : `${(Number(chRate) * 100).toFixed(1)}%`}<br><span class="muted" style="font-size:11px">${chLabel}</span></td>
                    <td class="num">${money(plan.cost)}${plan.cost === null || plan.cost === undefined ? "" : `<br><span class="muted" style="font-size:11px">${costParts(plan)}</span>`}</td>
                    <td class="num">${money(plan.net_ten)}</td>
                    <td class="num">${money(plan.net_nine)}</td>
                    <td class="num ${plan.expected_profit === null || plan.expected_profit === undefined ? "" : plan.expected_profit >= 0 ? "pos" : "neg"}">${plan.expected_profit === null || plan.expected_profit === undefined ? "—" : `${plan.expected_profit >= 0 ? "+" : "−"}${money(Math.abs(plan.expected_profit))}`}</td>
                    <td class="num">${plan.break_even_grade === null || plan.break_even_grade === undefined ? "none" : `Grade ${num(plan.break_even_grade)}`}</td>
                    <td><span class="${verdict.cls}"><b>${verdict.label}</b></span>${why ? `<br><span class="muted" style="font-size:11px">${esc(why)}</span>` : ""}</td>
                    <td class="num"><button class="chip" data-own="${esc(row.card_key)}" data-owned="1" data-name="${esc(row.name)}" aria-label="Remove ${esc(row.name)} from my cards">Remove</button></td>
                  </tr>`;
                }).join(" ")}
              </tbody>
            </table>
          </div>`}
          <details class="note-fold" style="margin-top:12px"><summary>How chance and profit are worked out</summary><div class="note-fold__body"><p class="tiny" style="margin:0"><b>Where the chance of a 10 comes from.</b> ${overridePct === null
            ? `Each row uses the card's own PSA 10 rate when its population has been read: the card's 10 count over every copy of that card PSA graded (PSA's report, through CompsAPI). Otherwise it uses its set's share: the set's PSA 10 count over every copy PSA graded${dated ? `, counts as of ${esc(dated)}` : ""} (published by CardTrack under CC-BY 4.0). ${own} of ${allRows.length} row${allRows.length === 1 ? " uses" : "s use"} the card's own rate, ${observed} ${observed === 1 ? "uses" : "use"} the set's${assumed ? `, and ${assumed} use 30% because no rate is stored, which the row says` : ""}. Either share describes the copies people sent in, not the odds that one copy grades 10.`
            : `Every row is valued at <b>${overridePct}%</b>, your own figure, instead of the observed rate.`}
            A <b>sale</b> value is the median of the stored PSA sales of that card in that grade (USD only, from CompsAPI's eBay sold listings); the row shows how many sales and which days they sold. The guide value is PriceCharting's published figure and is printed beside a sale value when one is used. Expected proceeds are the chance times the grade-10 value plus the rest times the grade-9 value, each after the sale fee (${(Number(data?.assumptions?.sell_fee_pct || 0.1325) * 100).toFixed(2)}% + ${money(data?.assumptions?.sell_fee_fixed)}) and ${money(data?.assumptions?.ship_graded)} postage on a slab. Grading costs the PSA fee, postage both ways (published rates or a clearly labelled default estimate) and ${money(data?.assumptions?.supplies)} supplies. <b>Grade it</b> means the expected profit over selling raw is at least ${money(plan_margin(allRows))}; <b>Sell it raw</b> means it is below zero; anything between is a <b>close call</b>. The break-even is the lowest grade whose value pays the cost and beats the raw sale.          </p></div></details>
        ` : `<p class="empty">No card matches this filter. <button class="btn btn--ghost btn--sm" type="button" data-collection-filter="all">Show all cards</button></p>`) : `
          <p class="empty">No card is yours yet. Open a card and press <b>I own this</b>.</p>
        `}
      </div>
    </div>
  </div>`;
}

// One grade-value cell: the value the plan used, and under it what it rests on. A sale
// value shows the count, the sold dates and, when the guide exists, the guide beside it.
const shortDay = (value) => {
  const text = String(value || "");
  return text.length === 10 ? text.slice(5) : text || "?";
};

// The cost cell prints every part of the cost, so the parts always add up to the number
// above them: the fee, the leg to the grader, the leg back and the supplies. A leg that is
// not set says so instead of a zero. Two short lines stay inside the narrow column and do
// not wrap: each line is kept whole, so the parts are read left to right, not stacked.
const costParts = (plan) => {
  const leg = (value) => (value === null || value === undefined ? "not set" : money(value));
  return [
    `fee ${money(plan.fee)} · to grader ${leg(plan.ship_out)}`,
    `back ${leg(plan.ship_return)} · supplies ${money(plan.supplies)}`,
  ].map((line) => `<span style="white-space:nowrap">${line}</span>`).join("<br>");
};

const valueCell = (value, source, guide, label) => {
  if (value === null || value === undefined) return `<td class="num">—<br><span class="muted" style="font-size:11px">no ${label} value</span></td>`;
  if (source && source.kind === "sale") {
    const count = Number(source.count || 0);
    const guideBit = guide === null || guide === undefined ? "" : `<br><span class="muted" style="font-size:11px">guide ${money(guide)}</span>`;
    const days = source.from === source.to ? shortDay(source.from) : `${shortDay(source.from)} to ${shortDay(source.to)}`;
    const tip = `${source.source || "sales"}: ${count} sale${count === 1 ? "" : "s"} sold ${source.from || "?"} to ${source.to || "?"}, read ${source.read_on || "?"}`;
    return `<td class="num" title="${esc(tip)}">${money(value)}<br><span class="muted" style="font-size:11px">median of ${count} sale${count === 1 ? "" : "s"}<br>${esc(days)}</span>${guideBit}</td>`;
  }
  const when = source && source.observed_on ? `, ${esc(source.observed_on)}` : "";
  return `<td class="num">${money(value)}<br><span class="muted" style="font-size:11px">guide value${when}</span></td>`;
};

const plan_margin = (rows) => {
  const found = rows.map((row) => row.plan?.margin).find((value) => value !== undefined);
  return found === undefined ? 10 : found;
};

function lastRunLine(run, createdAt = null) {
  if (run && (run.finished_at || run.started_at)) {
    const when = run.finished_at || run.started_at;
    const status = run.status ? ` — ${run.status}` : "";
    const error = run.status === "failed" && run.error ? `: ${run.error}` : "";
    return `<p class="tiny"><b>Last run:</b> ${esc(when)}${esc(status)}${esc(error)}</p>`;
  }
  if (createdAt) {
    return `<p class="tiny"><b>Last run:</b> not recorded in the job log; this result is dated ${esc(createdAt)}.</p>`;
  }
  return `<p class="tiny"><b>Last run:</b> not recorded yet.</p>`;
}

// The buy list: one rule, printed above the rows. Every number is the observation the
// list is ordered by, so a row cannot look better than the rule that put it there.
export function buyList(data, budget = 100) {
  const rows = data?.results || [];
  const total = Number(data?.total || rows.length);
  const rule = data?.rule || {};
  const priced = Number(rule.cards_priced || 0);
  const choices = rule.choices && rule.choices.length ? rule.choices : [10, 25, 50, 100, 250];
  const ruleText = rule.text
    || "Rule: the price is in the lowest quarter of the card's own 365-day range and the card still trades.";
  // What a fall had to beat: its set, its rarity and the whole catalogue. A bar is the
  // 10th percentile of that group's 90-print change, so "past the bar" means the card fell
  // further than nine cards in ten in that group. A group with too few cards sets none.
  const baseline = rule.baseline || {};
  const clears = Number(baseline.clears_all ?? baseline.signals ?? 0);
  const signals = Number(baseline.signals || 0);
  const proven = Boolean(data?.signals_proven);
  const bt = data?.backtest || { status: "not_built", passed: false };
  const btPeriods = Array.isArray(bt.period_list) ? bt.period_list : [];
  const gate = bt.gate || {};
  const costs = bt.costs || {};
  const baselineText = baseline.text || "";
  const bar = (part) => (part && part.bar !== null && part.bar !== undefined ? pct(part.bar) : "no bar");
  const signedPct = (value) => (value === null || value === undefined ? "—" : `${Number(value) > 0 ? "+" : ""}${Number(value).toFixed(2)}%`);
  const signedPp = (value) => (value === null || value === undefined ? "—" : `${Number(value) > 0 ? "+" : ""}${Number(value).toFixed(2)} pp`);
  const testedBudget = bt.budget;
  const budgetMismatch = bt.status !== "not_built" && testedBudget !== null && testedBudget !== undefined && Math.abs(Number(testedBudget) - Number(budget)) >= 0.005;
  const budgetNote = budgetMismatch
    ? ` The stored back-test was run under ${money(testedBudget, 0)}; this page shows cards under ${money(budget, 0)}, so no card here is called a signal.`
    : "";
  const headline = proven
    ? `${num(signals)} are signals.`
    : (bt.status === "not_built"
      ? `Back-test not run, so no card is called a signal. ${num(clears)} clear all three bars.`
      : `${num(clears)} clear all three bars, but are screen passes, not signals.${budgetNote}`);
  const sellPct = (Number(costs.sell_fee_pct ?? 0.1325) * 100).toFixed(2);
  const sellFixed = money(costs.sell_fee_fixed ?? 0.3);
  const shipRaw = money(costs.ship_raw ?? 5);
  const backtestBlock = bt.status === "not_built"
    ? `${lastRunLine(bt.last_run, bt.created_at)}
        <p class="tiny"><b>Back-test: not run.</b> ${esc(bt.reason || "No buy-screen back-test is stored yet.")}</p>`
    : `
        ${lastRunLine(bt.last_run, bt.created_at)}
        <p class="tiny"><b>Back-test: ${bt.passed ? "passed" : "failed"}.</b> ${esc(bt.reason || "")} Tested under ${money(bt.budget, 0)} on ${num(bt.signal_rows)} resolved signal outcomes against ${num(bt.baseline_rows)} baseline outcomes over ${num(bt.periods)} quarterly snapshots (2025-09-01 to 2026-09-01, each sold 90 days later; the newest sells on 2026-11-30).${budgetNote}</p>
        <p class="tiny">Each card is bought at the snapshot's last observed price and sold 90 days later after the sale fee (${sellPct}% + ${sellFixed}) and ${shipRaw} raw shipping: net return = (net sale − start price) / start price. Baseline: every other liquid card in the same $5 to ${money(bt.budget ?? 100, 0)} band that also passes the fee rule (at least ${num(bt.screen?.rules?.min_recovery_gain_pct ?? rule.min_recovery_gain_pct ?? 10)}% gain after fees if back at its 90-print-ago price), with at least 10 prints in 90 days, observed within 14 days, and a resolved 90-day outcome. A period is a win when at least ${num(gate.min_signal_per_fold ?? 10)} signals resolved and their mean net return was higher than the baseline's.</p>
        <p class="tiny"><b>Gate:</b> ${esc(gate.text || "The screen is called a signal only when it beats the baseline.")}</p>
        ${btPeriods.length ? `<div class="rtable-wrap" style="margin-top:8px"><table class="rtable">
          <thead><tr><th>Period (buy → sell)</th><th class="num">Signal outcomes</th><th class="num">Signal mean net</th><th class="num">Baseline mean net</th><th class="num">Signal edge</th><th>Beat baseline?</th></tr></thead>
          <tbody>
            ${btPeriods.map((period) => {
              const s = (period.groups && period.groups.signal) || {};
              const b = (period.groups && period.groups.baseline) || {};
              const edge = s.mean_net_return === null || s.mean_net_return === undefined || b.mean_net_return === null || b.mean_net_return === undefined ? null : Number(s.mean_net_return) - Number(b.mean_net_return);
              return `<tr><td>${esc(period.snapshot)} → ${esc(period.resolve)}</td><td class="num">${num(s.rows || 0)}</td><td class="num">${signedPct(s.mean_net_return)}</td><td class="num">${signedPct(b.mean_net_return)}</td><td class="num">${signedPp(edge)}</td><td>${period.win ? "yes" : "no"}</td></tr>`;
            }).join("")}
            ${(() => {
              const s = (bt.overall && bt.overall.signal) || {};
              const b = (bt.overall && bt.overall.baseline) || {};
              const edge = s.mean_net_return === null || s.mean_net_return === undefined || b.mean_net_return === null || b.mean_net_return === undefined ? null : Number(s.mean_net_return) - Number(b.mean_net_return);
              return `<tr><td><b>All ${num(bt.periods)} periods</b></td><td class="num">${num(s.rows || 0)}</td><td class="num">${signedPct(s.mean_net_return)}</td><td class="num">${signedPct(b.mean_net_return)}</td><td class="num">${signedPp(edge)}</td><td>${bt.fold_wins} of ${bt.periods} periods</td></tr>`;
            })()}
          </tbody>
        </table></div>` : ""}`;
  return `
  <div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">Buy list</p>
      <h1 class="page-title">Cards near their low.</h1>
      <p class="page-sub">${num(total)} of ${num(priced)} priced cards under ${money(budget, 0)} pass the screen. ${headline} Ordered by the biggest 90-print fall. A screen on observed prices, not a forecast.</p>
      <div class="page-meta"><span class="demo-note">Observed prices, not sales</span></div>
    </div>

    <div class="wrap">
      <div class="toolbar">
        <div class="toolbar__group">
          <span class="tiny" style="align-self:center;margin-right:4px">Budget</span>
          ${choices.map((value) => `<a class="chip ${Number(budget) === value ? "is-on" : ""}" href="#/buy/${value}">Under ${money(value, 0)}</a>`).join("")}
        </div>
      </div>

      <div class="panel">
        <details class="note-fold" style="margin-top:0"><summary>How this list is chosen and tested</summary><div class="note-fold__body">
        <p class="tiny" style="margin-top:0"><b>${esc(ruleText)}</b> The rank is the 90-print change, biggest fall first, so the number each row is sorted by is the number it shows.</p>
        ${rule.fee_excluded ? `<p class="tiny"><b>${esc(rule.fee_text || "")}</b></p>` : ""}
        <p class="tiny"><b>${esc(baselineText)}</b> ${num(Number(baseline.cards_measured || 0))} cards have a 90-print change to measure; the whole catalogue's bar is ${pct(baseline.catalogue ? baseline.catalogue.bar : null)} (its median change is ${pct(baseline.catalogue ? baseline.catalogue.median : null)}). The bars column prints the three bars for each row. A card that clears all three bars may still be a screen pass rather than a signal: the back-test above decides that.</p>
        ${backtestBlock}
        <p class="tiny"><b>A low price is not a reason to buy on its own.</b> A card at its yearly low can keep falling. The range comes from one year of TCGplayer aggregate values, and a card that was reprinted or rotated out of play can stay low for a long time. A fall of more than half in three months is left out on purpose: that is a collapse or one bad value, not a dip. What would make this wrong: the fall has a cause that has not stopped, the card does not sell when you want to sell it, or the price is an aggregate no buyer actually paid.</p>
        </div></details>
        ${rows.length ? `
          <div class="rtable-wrap" style="margin-top:12px">
            <table class="rtable">
              <thead><tr>
                <th>Card</th>
                <th class="num">Price</th>
                <th class="num">90-print change</th>
                <th class="num">Gain after fees<br><span class="muted" style="font-weight:400;font-size:9.5px;letter-spacing:.04em">at old 90-print price</span></th>
                <th class="num">Must beat<br><span class="muted" style="font-weight:400;font-size:9.5px;letter-spacing:.04em">set · rarity · all</span></th>
                <th class="num">30-print change</th>
                <th class="num">1-year low</th>
                <th class="num">Year range</th>
                <th class="num">Prints 90d</th>
                <th class="num">Observed</th>
              </tr></thead>
              <tbody>
                ${rows.map((row) => `<tr data-href="#/card/${encodeURIComponent(row.card_key)}">
                  <td><span class="name-cell">${artwork(row, false)}<span><b>${esc(row.name)}</b><span>${esc(row.set_name || row.set_id)} · ${esc(row.local_id)}${row.rarity ? ` · ${esc(row.rarity)}` : ""}${variantSuffix(row)}</span></span></span></td>
                  <td class="num">${money(row.price)}</td>
                  <td class="num neg">${pct(row.change_90)}<br><span class="muted" style="font-size:11px">${(() => {
                    const bl = row.baseline || {};
                    if (bl.clears_all) return proven ? "signal: clears all three bars" : "clears all three bars, not called a signal";
                    const passed = ["set", "rarity", "catalogue"].filter((k) => bl[k] && bl[k].beats === true).length;
                    return `clears ${passed} of 3 bars`;
                  })()}</span></td>
                  <td class="num">${signedPct(row.recovery_gain_pct)}</td>
                  <td class="num">${(() => {
                    const bl = row.baseline || {};
                    return ["set", "rarity", "catalogue"]
                      .map((k) => `<span title="${esc((bl[k] && bl[k].group) || k)}: ${bl[k] && bl[k].count !== undefined ? num(bl[k].count) : 0} card(s)">${bar(bl[k])}</span>`)
                      .join(" · ");
                  })()}</td>
                  <td class="num ${row.change_30 === null ? "" : row.change_30 >= 0 ? "pos" : "neg"}">${pct(row.change_30)}</td>
                  <td class="num">${money(row.low_365)}</td>
                  <td class="num">${row.range_pct === null || row.range_pct === undefined ? "—" : `${num(row.range_pct)}%`}</td>
                  <td class="num">${num(row.prints_90)}</td>
                  <td class="num">${esc(row.asof || "—")}</td>
                </tr>`).join(" ")}
              </tbody>
            </table>
          </div>
          <p class="tiny" style="margin-top:10px">Showing ${num(rows.length)} of ${num(total)} under ${money(budget, 0)}, biggest 90-print fall first. A card needs a full year of prices to be listed.</p>
        ` : `
          <p class="empty" style="margin-top:12px">No card passes this rule under ${money(budget, 0)}. Raise the budget or wait for the next capture.</p>
        `}
      </div>
    </div>
  </div>`;
}

function tableView(rows) {
  return `<div class="rtable-wrap"><table class="rtable">
    <thead><tr><th>Card</th><th>Forecast</th><th class="num">Price</th><th class="num">30 prints</th><th class="num">90 prints</th><th class="num">Prints 90d</th><th class="num">Observed</th></tr></thead>
    <tbody>
      ${rows.map(({ card, m }) => {
        const forecast = forecastBadge(card);
        return `<tr data-href="#/card/${encodeURIComponent(card.card_key)}">
        <td><span class="name-line"><span class="name-cell">${artwork(card, false)}<span><b>${esc(card.name)}</b><span>${esc(card.set_name || card.set_id)} · ${esc(card.local_id)}${variantSuffix(card)}</span></span></span>${ownButton(card)}</span></td>
        <td><span class="forecast-pill is-${forecast.tone}" title="${esc(forecast.detail)}">${esc(forecast.label)}</span></td>
        <td class="num">${m.priced ? `${moneyIn(m.price, m.currency)}${m.measure === "guide" ? ` <span class="muted">guide</span>` : m.currency !== "USD" ? ` <span class="muted">${esc(m.currency)}${m.measure === "trend" ? " trend" : ""}</span>` : ""}` : "—"}</td>
        <td class="num ${m.change30 === null ? "" : m.change30 >= 0 ? "pos" : "neg"}">${pct(m.change30)}</td>
        <td class="num ${m.change90 === null ? "" : m.change90 >= 0 ? "pos" : "neg"}">${pct(m.change90)}</td>
        <td class="num">${num(m.prints90)}</td>
        <td class="num">${esc(m.observedDate || "—")}</td>
      </tr>`;
      }).join("")}
    </tbody>
  </table></div>`;
}

// ── card page ───────────────────────────────────────────────────────────────

// The Forecast section. A call appears only when the API says the direction beat the
// base rate on cards the model had not seen; every other card prints the back-test that
// decided it, so a refusal can be checked instead of taken on trust.
function rateText(value) {
  return value === null || value === undefined ? "—" : `${(Number(value) * 100).toFixed(1)}%`;
}

function liftText(value) {
  return value === null || value === undefined ? "—" : `${Number(value) >= 0 ? "+" : ""}${Number(value).toFixed(2)} pp`;
}

function forecastEvidence(f) {
  const scopes = (f.gate && f.gate.scopes) || f.scope_evidence || {};
  const keys = ["rise", "sink"].filter((key) => scopes[key]);
  if (!keys.length) return "";
  const labels = { rise: "Predicted to rise", sink: "Predicted to sink" };
  const rows = keys.map((key) => {
    const s = scopes[key];
    return `<tr>
      <td>${labels[key]}</td>
      <td class="num">${num(s.rows || 0)}</td>
      <td class="num">${num(s.cards || 0)}</td>
      <td class="num">${rateText(s.hit_rate)}</td>
      <td class="num">${rateText(s.base_rate)}</td>
      <td class="num">${liftText(s.lift_pp)}</td>
      <td class="num">${num(s.fold_wins || 0)} of ${num(s.periods || 0)}</td>
      <td>${s.passes ? "passed" : "failed"}</td>
    </tr>`;
  }).join("");
  return `<div class="rtable-wrap" style="margin-top:10px"><table class="rtable">
      <thead><tr>
        <th>Held-out calls</th>
        <th class="num">Called outcomes</th>
        <th class="num">Cards</th>
        <th class="num">Hit rate</th>
        <th class="num">Base rate</th>
        <th class="num">Lift</th>
        <th class="num">Periods won</th>
        <th>Gate</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <p class="tiny" style="margin-top:8px">Hit rate is the share of called cards that moved that way 90 days later. Base rate is the share of all held-out cards that moved that way in the same period. Lift is the gap in percentage points. A direction publishes cards only when it passes the gate.</p>`;
}

function forecastPanel(forecast) {
  const f = forecast || null;
  if (!f || f.status === "not_built") {
    return `<section class="section section--tight section--alt">
      <div class="wrap">
        <div class="section-head"><div class="section-head__text"><p class="eyebrow">Forecast</p><h2 class="section-title">No forecast is built yet.</h2></div><span class="demo-note">Not built</span></div>
        <div class="panel">${lastRunLine(f?.last_run, f?.created_at)}<p class="tiny">${esc((f && f.reason) || "No model has been fitted and back-tested yet. Until one is, this page shows the observed price and its history and nothing about the future.")}</p></div>
      </div>
    </section>`;
  }
  const gate = f.gate || {};
  const scopes = gate.scopes || f.scope_evidence || {};
  const split = f.split || {};
  const rules = f.rules || {};
  const thresholds = f.thresholds || {};
  const horizon = Number(f.horizon_days || 90);
  const riseLine = Math.round(Number(thresholds.rise_min_probability ?? 0.6) * 100);
  const sinkLine = Math.round(Number(thresholds.sink_max_probability ?? 0.5) * 100);
  const evidence = forecastEvidence(f);
  const method = `<p class="tiny">${esc(f.method_text || "")} It reads only past market movement: changes over 30 and 90 prints, position in the 365-day range, volatility, print count and price. The price is a TCGplayer aggregate value, not a sale price.</p>`;
  const inputsLine = f.eligibility && f.eligibility.eligible
    ? `<p class="tiny"><b>This card has the inputs the model needs.</b> No call is published for it, so this page states what the card did and nothing about what it might do.</p>`
    : `<p class="tiny"><b>This card is also missing inputs the model needs:</b> ${esc((f.eligibility && f.eligibility.missing || []).join("; ") || "a mapped USD price series")}.</p>`;
  const p = f.prediction;
  if ((f.status === "published" || f.status === "no_call") && p) {
    const chanceRise = rateText(p.probability_rise);
    const chanceSink = rateText(p.probability_sink ?? 1 - p.probability_rise);
    const risePct = Math.max(0, Math.min(100, Number(p.probability_rise) * 100));
    const sinkPct = Math.max(0, Math.min(100, Number(p.probability_sink ?? 1 - Number(p.probability_rise)) * 100));
    if (p.direction === "rise" || p.direction === "sink") {
      const direction = p.direction;
      const other = direction === "rise" ? "sink" : "rise";
      const scope = scopes[direction] || {};
      const otherScope = scopes[other] || {};
      return `<section class="section section--tight section--alt">
        <div class="wrap">
          <div class="section-head"><div class="section-head__text"><p class="eyebrow">Forecast</p><h2 class="section-title">${num(horizon)}-day forecast</h2></div><span class="demo-note">Back-tested</span></div>
          <div class="panel">
            <div class="forecast-hero is-${direction}">
              <div class="forecast-badge" aria-hidden="true">${direction === "rise" ? "↑" : "↓"}</div>
              <div class="forecast-hero__copy">
                <h3>Predicted to ${direction} over ${num(horizon)} days</h3>
                <p>From ${money(p.price)} observed ${esc(p.asof)} · right ${rateText(scope.hit_rate)} of the time on unseen cards.</p>
                <div class="forecast-meter">
                  <div class="forecast-meter__row"><span>Chance of rise</span><b>${chanceRise}</b></div>
                  <div class="forecast-meter__track"><i style="width:${risePct.toFixed(1)}%"></i></div>
                  <div class="forecast-meter__row"><span>Chance of sink</span><b>${chanceSink}</b></div>
                  <div class="forecast-meter__track"><i style="width:${sinkPct.toFixed(1)}%"></i></div>
                </div>
              </div>
            </div>
            <p class="tiny" style="margin-top:12px">Rise needs ${riseLine}% or more. Sink needs ${sinkLine}% or less. On unseen cards: ${rateText(scope.hit_rate)} hit rate vs ${rateText(scope.base_rate)} base, ${num(scope.fold_wins || 0)} of ${num(scope.periods || 0)} periods won.${otherScope.passes ? "" : ` The ${other} direction did not pass its gate.`}</p>
            <details class="note-fold"><summary>How this call is tested</summary><div class="note-fold__body">
              ${evidence}
              ${method}
              ${lastRunLine(f.last_run, f.created_at)}
              <p class="tiny"><b>Estimates, not promises.</b> A model can be right most of the time and wrong about one card.</p>
            </div></details>
          </div>
        </div>
      </section>`;
    }
    return `<section class="section section--tight section--alt">
      <div class="wrap">
        <div class="section-head"><div class="section-head__text"><p class="eyebrow">Forecast</p><h2 class="section-title">${num(horizon)}-day forecast</h2></div><span class="demo-note">No call</span></div>
        <div class="panel">
          <div class="forecast-hero">
            <div class="forecast-badge" aria-hidden="true">→</div>
            <div class="forecast-hero__copy">
              <h3>No clear direction</h3>
              <p>From ${money(p.price)} observed ${esc(p.asof)} · rise needs ${riseLine}% or more, sink needs ${sinkLine}% or less.</p>
              <div class="forecast-meter">
                <div class="forecast-meter__row"><span>Chance of rise</span><b>${chanceRise}</b></div>
                <div class="forecast-meter__track"><i style="width:${risePct.toFixed(1)}%"></i></div>
                <div class="forecast-meter__row"><span>Chance of sink</span><b>${chanceSink}</b></div>
                <div class="forecast-meter__track"><i style="width:${sinkPct.toFixed(1)}%"></i></div>
              </div>
            </div>
          </div>
          <details class="note-fold"><summary>How this call is tested</summary><div class="note-fold__body">
            ${evidence}
            ${method}
            ${lastRunLine(f.last_run, f.created_at)}
          </div></details>
        </div>
      </div>
    </section>`;
  }
  return `<section class="section section--tight section--alt">
    <div class="wrap">
      <div class="section-head"><div class="section-head__text"><p class="eyebrow">Forecast</p><h2 class="section-title">No forecast for this card.</h2></div><span class="demo-note">${f.status === "refused" && f.published_slices && f.published_slices.length ? "No call stored" : "Did not pass the gate"}</span></div>
      <div class="panel">
        <p class="tiny" style="margin-top:0"><b>${esc(f.reason || "The model did not pass the gate on cards it had not seen, so no prediction is published.")}</b></p>
        ${inputsLine}
        <details class="note-fold"><summary>Why there is no call</summary><div class="note-fold__body">
          ${evidence}
          <p class="tiny"><b>How the gate works.</b> ${esc(gate.text || "")}</p>
          <p class="tiny"><b>The test.</b> The model reads the card's own TCGplayer aggregate price and predicts whether the price is higher or lower over ${num(horizon)} days. It was fitted on ${num(split.train_rows)} resolved outcomes from ${num(split.train_cards)} cards, tested on ${num(split.test_rows)} outcomes from ${num(split.test_cards)} cards it had not seen, and refitted on all of them only after the gate was decided. Snapshots: ${esc((((f.samples || {}).snapshots) || []).join(", ") || "—")}. Eligible: price at least ${money(rules.min_price)}, ${num(rules.min_prints_90)} prints in 90 days, the five indicators present, and a price seen within ${num(rules.staleness_days)} days of the newest data.</p>
          ${lastRunLine(f.last_run, f.created_at)}
          <p class="tiny"><b>A back-test is not a promise.</b> Prices are TCGplayer aggregate values, not sale prices.</p>
        </div></details>
      </div>
    </div>
  </section>`;
}

export function forecastPage(report, list, direction = "rise") {
  const f = report || null;
  const dir = direction === "sink" ? "sink" : "rise";
  const dirWord = dir === "sink" ? "sink" : "rise";
  if (!f || f.status !== "published") {
    return `<div class="page">
      <div class="wrap page-head">
        <p class="eyebrow">Forecast</p>
        <h1 class="page-title">No forecast is published yet.</h1>
        <p class="page-sub">A direction shows cards only after it beats the base rate on unseen cards.</p>
      </div>
      <div class="wrap">
        <div class="panel">
          ${lastRunLine(f?.last_run, f?.created_at)}
          <p class="tiny"><b>${esc((f && f.reason) || "The forecast model has not been fitted and back-tested yet.")}</b></p>
          ${f && f.status !== "not_built" ? forecastEvidence(f) : ""}
          ${f && f.gate && f.gate.text ? `<p class="tiny"><b>How the gate works.</b> ${esc(f.gate.text)}</p>` : ""}
          <a class="btn btn--ghost btn--sm" style="margin-top:16px" href="#/home">Back to Discover</a>
        </div>
      </div>
    </div>`;
  }
  const gate = f.gate || {};
  const scopes = gate.scopes || f.scope_evidence || {};
  const current = f.current || {};
  const by = current.by_direction || {};
  const riseCount = Number(by.rise || 0);
  const sinkCount = Number(by.sink || 0);
  const noneCount = Number(by.none || 0);
  const thresholds = f.thresholds || {};
  const horizon = Number(f.horizon_days || 90);
  const riseLine = Math.round(Number(thresholds.rise_min_probability ?? 0.6) * 100);
  const sinkLine = Math.round(Number(thresholds.sink_max_probability ?? 0.5) * 100);
  const published = f.published_slices || [];
  const dirPublished = published.includes(dir);
  const rows = dirPublished ? (list?.results || []) : [];
  const total = Number(list?.total || rows.length);
  const riseScope = scopes.rise || {};
  const sinkScope = scopes.sink || {};
  const changeCell = (value) => `<td class="num ${value === null || value === undefined ? "" : Number(value) >= 0 ? "pos" : "neg"}">${pct(value)}</td>`;
  const table = rows.length ? `
    <div class="rtable-wrap" style="margin-top:12px">
      <table class="rtable">
        <thead><tr>
          <th>Card</th>
          <th class="num">Chance of ${dirWord}</th>
          <th class="num">Price</th>
          <th class="num">30 prints</th>
          <th class="num">90 prints</th>
          <th class="num">Prints 90d</th>
        </tr></thead>
        <tbody>
          ${rows.map((row) => {
            const riseChance = Number(row.probability_rise) * 100;
            const sinkChance = Number(row.probability_sink ?? 1 - Number(row.probability_rise)) * 100;
            const callChance = dir === "rise" ? riseChance : sinkChance;
            const tone = dir === "rise" ? "is-rise" : "is-sink";
            return `<tr data-href="#/card/${encodeURIComponent(row.card_key)}">
              <td><span class="name-cell">${artwork(row, false)}<span><b>${esc(row.name)}</b><span>${esc(row.set_name || row.set_id)} · ${esc(row.local_id)}${row.rarity ? ` · ${esc(row.rarity)}` : ""}${variantSuffix(row)}</span></span></span></td>
              <td class="num"><span class="chance-cell"><span class="chance-bar ${tone}"><i style="width:${callChance.toFixed(1)}%"></i></span><b>${callChance.toFixed(1)}%</b></span></td>
              <td class="num">${money(row.price)}<br><span class="muted" style="font-size:11px">${esc(row.asof || "—")}</span></td>
              ${changeCell(row.change_30)}
              ${changeCell(row.change_90)}
              <td class="num">${num(row.prints_90)}</td>
            </tr>`;
          }).join(" ")}
        </tbody>
      </table>
    </div>
    <p class="tiny" style="margin-top:10px">Showing ${num(rows.length)} of ${num(total)} called to ${dirWord}, highest chance first. Each call starts from the price shown and looks ${num(horizon)} days ahead.</p>`
    : `<p class="empty" style="margin-top:12px">No card is predicted to ${dirWord}.</p>`;
  return `<div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">Forecast · ${num(horizon)} days</p>
      <h1 class="page-title">Rise or sink, in ${num(horizon)} days.</h1>
      <p class="page-sub">${num(riseCount)} cards are called to rise, ${num(sinkCount)} to sink, and ${num(noneCount)} have no clear direction.</p>
      <div class="page-meta"><span class="demo-note">Back-tested on cards the model had not seen</span></div>
    </div>
    <div class="wrap">
      <div class="stat-cards">
        <a class="stat-card is-rise" href="#/forecast/rise">
          <span>Predicted to rise</span><b>${num(riseCount)}</b>
          <small>Chance ${riseLine}% or more · right ${rateText(riseScope.hit_rate)} on unseen cards</small>
        </a>
        <a class="stat-card is-sink" href="#/forecast/sink">
          <span>Predicted to sink</span><b>${num(sinkCount)}</b>
          <small>Chance ${sinkLine}% or less · right ${rateText(sinkScope.hit_rate)} on unseen cards</small>
        </a>
        <div class="stat-card is-none">
          <span>No clear direction</span><b>${num(noneCount)}</b>
          <small>Chance between ${sinkLine}% and ${riseLine}%</small>
        </div>
      </div>
      <div class="toolbar">
        <div class="toolbar__group">
          <span class="tiny" style="align-self:center;margin-right:4px">Show</span>
          <a class="chip ${dir === "rise" ? "is-on" : ""}" href="#/forecast/rise">Rise (${num(riseCount)})</a>
          <a class="chip ${dir === "sink" ? "is-on" : ""}" href="#/forecast/sink">Sink (${num(sinkCount)})</a>
        </div>
      </div>
      <div class="panel">
        <p class="tiny" style="margin-top:0"><b>How a call is made.</b> Every eligible card gets a chance of a higher price in ${num(horizon)} days. Rise needs ${riseLine}% or more. Sink needs ${sinkLine}% or less. Between is no clear direction.</p>
        ${!dirPublished ? `<p class="empty" style="margin-top:12px">The ${dirWord} direction did not pass the gate, so no ${dirWord} cards are listed.</p>` : table}
        <p class="tiny" style="margin-top:10px"><b>Estimates, not promises.</b> Prices are TCGplayer aggregates, not sale prices. The model sees only past prices.</p>
        <details class="note-fold"><summary>How the model is tested</summary><div class="note-fold__body">
          ${forecastEvidence(f)}
          <p class="tiny"><b>Method.</b> ${esc(f.method_text || "")}</p>
          <p class="tiny"><b>Gate.</b> ${esc(gate.text || "")}</p>
          ${lastRunLine(f.last_run, f.created_at)}
          <p class="tiny">The model does not know about reprints, rotation, news, listings or supply. A back-test can be right on average and wrong about one card.</p>
        </div></details>
      </div>
    </div>
  </div>`;
}

export function cardPage(card, { series, days }) {
  const basis = S.metrics(card);
  const v = S.verdict(card);
  const variantOrder = { normal: 0, holofoil: 1, reverse_holofoil: 2, first_edition_normal: 3, first_edition_holofoil: 4 };
  const variants = [...(card.variants || [])];
  if (!variants.some((variant) => variant.card_key === card.card_key)) variants.push(card);
  variants.sort((a, b) => (variantOrder[a.variant] ?? 9) - (variantOrder[b.variant] ?? 9)
    || String(a.variant || "").localeCompare(String(b.variant || "")));
  // Two different questions: is there an observation to quote (one is enough), and are
  // there enough to draw a line (two is the minimum)?
  const points = series?.points || [];
  // A Cardmarket trend bar carries no average value, so it cannot become a point on a
  // price line: `real` counts only the values that can be drawn, and the chip below
  // names the measure instead of drawing it as a price.
  const values = points.map((p) => p.market).filter((v) => Number.isFinite(Number(v)));
  const hasObs = points.length > 0;
  const real = values.length > 1;
  // Anchor every money figure on the observed price — the same headline the home page
  // and its rails read — falling back to the last point of the charted series.
  // Otherwise the hero, the chart and the grading ladder quote three different prices
  // for the same card on the same screen.
  const headline = Number(card.observed_price) > 0 ? Number(card.observed_price) : null;
  const observed = headline ?? (hasObs ? points[points.length - 1].market : null);
  const observedChange = card.observed_change30 === null || card.observed_change30 === undefined
    ? null
    : Number(card.observed_change30);
  // The day the price on screen was observed. A series can run to a later bar, or stop
  // long ago, so the headline's own date is what the chip must state: a 2024 price is
  // not made current by a chart drawn from it.
  const observedOn = card.observed_date
    || (hasObs ? points[points.length - 1].observed || points[points.length - 1].date : null);
  const m = observed && basis.price ? scaleMoney(basis, observed / basis.price) : basis;
  // What the currency chip says about the source of the number. A trend is named as a
  // trend: the card page must never present it as an average price.
  const currencyChip = card.observed_measure === "guide" && card.observed_currency === "USD"
    ? " · PriceCharting guide · ungraded"
    : card.observed_currency && card.observed_currency !== "USD"
      ? ` · ${esc(card.observed_currency)} · ${card.observed_measure === "trend" ? "Cardmarket trend · no average published" : "Cardmarket guide"}`
      : real ? ` · ${esc(series.source_id)}` : "";
  const changes = {
    d30: S.changeOver(values, Math.min(30, values.length - 1)),
    d90: S.changeOver(values, Math.min(90, values.length - 1)),
  };
  // The advanced panel reads the observation-grid indicators the API computes from
  // the card's prints (packages/indicators). It used to run RSI/MACD/Bollinger in the
  // browser over the chart's forward-filled prices, which measures the marketplace's
  // publication cadence rather than the card.
  const sig = card.signals || null;
  const sigValue = (key, field = "value") => (sig && sig[key] ? sig[key][field] : null);
  const sigMoney = (key, field) => {
    const value = sigValue(key, field);
    return value === null || value === undefined ? "—" : money(value);
  };
  const sigNum = (key, digits = 1, field = "value") => {
    const value = sigValue(key, field);
    return value === null || value === undefined ? "—" : Number(value).toFixed(digits);
  };
  // A missing percentage is an em dash, not "—%", which reads as a measured value.
  const sigPct = (key, digits = 1) => {
    const value = sigValue(key);
    return value === null || value === undefined ? "—" : `${Number(value).toFixed(digits)}%`;
  };
  const sigPrints = (key) => (sigValue(key, "n_obs") ? `${sigValue(key, "n_obs")} prints` : "");
  const sigLevel = (name) => {
    const value = sig && sig.levels ? sig.levels[name] : null;
    if (!value) return "—";
    return `${money(value.price)}${value.status === "confirmed" ? "" : " · weak"}`;
  };
  // One 30-print number for the whole page: the observed change when the catalogue has
  // it, otherwise the arithmetic on the series, otherwise nothing. The hero, the copy
  // and the chart caption must not disagree about the same window.
  const chg30 = observedChange !== null
    ? observedChange
    : real && changes.d30 !== null ? changes.d30 : m.change30;
  const comparables = card._comps || [];
  // Graded sales are imported evidence, not a valuation: one row per sale, and a median
  // only per grader and grade, only when those sales share a currency.
  const graded = card.graded || { count: 0, grades: [], sales: [] };
  // A quote is a price guide's value for a grade, not a sale. It fills a grade that has
  // no sale, and every row that uses one says so.
  const quotes = card.quotes || [];
  // Why the guide read refused this card. A missing value with no reason reads as "nobody
  // looked"; the worker knows which refusal it was and the page names it.
  const quoteRefusal = card.quote_refusal || null;
  // A refusal is the newest word on the card, so it wins over stored values. A value read
  // from a page that the next read found to be another printing is not this card's, and
  // the page must not print it beside the reason the read gave.
  const guideQuotes = quoteRefusal ? [] : quotes;
  // A guide table can hold values from two pages: the card's own page (grades 1-9.5 and
  // each company at 10) and the set listing (Ungraded, Grade 9, PSA 10 for the whole set).
  // Each page therefore gets its own line, instead of one line describing every row from
  // whichever row happened to be first.
  const guidePages = [
    ...new Map(quotes.filter((q) => q.source_url).map((q) => [q.source_url, q])).values(),
  ];
  const sourceNote = (q) => q.picked_by === "printing"
    ? `PriceCharting lists more than one printing under this name and number, so this card's variant (${esc(card.variant || "unknown")}) chose the page, and the page's heading was read back to check it names that printing.`
    : q.picked_by === "search"
      ? "The search result was this page, so no printing had to be chosen."
      : q.picked_by === "set_page"
        ? "The value came from the set page, which lists every card in the set with its Ungraded, Grade 9 and PSA 10 values in one table. The row was matched to this card by its number and printing."
        : "How this page was chosen was not recorded for this older read; check the page before trusting it.";
  // The ladder is arithmetic on those sales and on a fee schedule that was imported with
  // its source page. A card with no fee row has no ladder, and says which company is missing.
  const grading = card.grading || { ladders: [], refusals: [], assumptions: null };
  // The observed chance of a 10 for this card's set. It is the set's share, not this
  // card's, and the sentence says so beside the number.
  const gem = card.gem_rate || null;
  // The card's own population beats its set's rate, and the sentence says which one it is.
  const pop = card.card_pop || null;
  const spec = card.card_spec || null;
  // Postage is two numbers from two different places: the return leg is a company chart,
  // the outbound leg is the owner's own cost because no company publishes it. The page
  // names which is which instead of printing one total as if both were published.
  // A quote read before the pick was recorded still names its page. That page was read
  // again later and its own heading compared to the card's variant, so the page can say
  // when the heading names a different printing — without inventing how it was chosen.
  const pageCheckLine = (quote, c) => {
    const named = (quote.page_names || "").split(",").map((s) => s.trim()).filter(Boolean).join(", ");
    const variant = String(c.variant || "unknown").replace(/_/g, " ");
    const when = esc(quote.page_checked_at || "");
    if (quote.page_check === "other_printing") {
      return `<p class="tiny" style="margin-top:6px;color:#f6d79a"><b>Printing check.</b> I read this page's heading again on ${when} and it names ${esc(named)}, not the ${esc(variant)} printing this card is. These values may be another printing's, so check the page before you use them.</p>`;
    }
    if (quote.page_check === "no_printing") {
      return `<p class="tiny" style="margin-top:6px;color:#f6d79a"><b>Printing check.</b> I read this page's heading again on ${when} and it names no printing, but this card is the ${esc(variant)} printing. These values may be the plain printing's, so check the page before you use them.</p>`;
    }
    return `<p class="tiny" style="margin-top:6px">Printing check: I read this page's heading again on ${when} and ${named ? `it names ${esc(named)}, the printing this card is` : "it names no printing, which is the plain printing this card is"}. How the page was chosen is still not recorded.</p>`;
  };
  const postageLine = (company, postage) => {
    const to = postage && postage.to_grader;
    const back = postage && postage.from_grader;
    const describe = (leg) => {
      const basis = leg.basis || leg.source_kind || "estimate";
      if (basis === "user") return `your figure, set ${esc(leg.verified_at)}`;
      if (basis === "estimate") {
        return `default estimate, checked ${esc(leg.verified_at)}${leg.source_url ? `, <a href="${esc(leg.source_url)}" target="_blank" rel="noopener">basis</a>` : ""}`;
      }
      return `published rate, read ${esc(leg.verified_at)}`;
    };
    const parts = [];
    parts.push(to
      ? `to ${esc(company)} ${money(to.amount)} — ${describe(to)}`
      : `to ${esc(company)} not recorded — ${esc(company)} publishes no inbound rate because you ship it. Set yours with <code>scripts/set_grading_postage.py --company ${esc(company)} --to-grader &lt;amount&gt;</code>`);
    if (back) {
      const basis = back.basis || back.source_kind || "estimate";
      const band = `${back.min_cards}-${back.max_cards === null ? "+" : back.max_cards} cards, up to ${back.max_insured_value === null ? "any declared value" : money(back.max_insured_value)} declared`;
      const where = basis === "user" || basis === "estimate"
        ? describe(back)
        : `${esc(company)} return chart, ${band}, read ${esc(back.verified_at)}${back.source_url ? `, <a href="${esc(back.source_url)}" target="_blank" rel="noopener">page</a>` : ""}`;
      parts.push(`back ${money(back.amount)} — ${where}`);
    } else {
      parts.push(`back not recorded — no ${esc(company)} band covers ${money(postage && postage.declared_value_used)} declared`);
    }
    return `Postage · ${parts.join(" · ")}`;
  };
  const hue = hashHue(card.card_key);

  return `
  <div class="page">
    <div class="detail-hero" style="--h:${hue};--s:68%">
      <div class="detail-atmos" aria-hidden="true">
        <span class="orb orb--a"></span>
        <span class="orb orb--b"></span>
      </div>
      <div class="wrap">
        <div class="crumbs" style="margin-bottom:26px">
          <a href="#/home">Discover</a><span>/</span><a href="#/opportunities">Catalogue</a><span>/</span><span>${esc(card.name)}</span>
        </div>
        <div class="detail">
          <div class="detail-art">${artwork(card, true)}</div>
          <div class="detail-copy">
            <p class="eyebrow eyebrow--accent">${esc(v.label)} · ${real ? "observed series" : "no observed series"}</p>
            <h1 class="detail-name">${esc(card.name)}</h1>
            <p class="detail-set">${esc(card.set_name || card.set_id)} · #${esc(card.local_id)}${card.rarity ? ` · ${esc(card.rarity)}` : ""}${card.variant ? ` · ${esc(S.variantLabel(card.variant))}` : ""}${card.illustrator ? ` · ${esc(card.illustrator)}` : ""}</p>
            <div class="detail-price-row">
              <span class="detail-price">${moneyIn(m.price, m.currency)}</span>
              ${card.observed_measure === "guide" ? "" : `<span class="detail-chg ${chg30 >= 0 ? "pos" : "neg"}">${pct(chg30)} <span class="muted" style="font-size:12px">/ 30d</span></span>`}
              ${headline || real
                ? `<span class="chip" style="height:26px;font-size:11px">observed ${esc(observedOn || "")}${currencyChip}</span>`
                : `<span class="demo-note">No price observed</span>`}
            </div>
            ${card.raw_note ? `<p class="tiny" style="margin-top:8px;max-width:62ch"><b>Raw price from the guide, not from the marketplace.</b> ${esc(card.raw_note)}.${card.raw_guide ? ` <a href="${esc(card.raw_guide.source_url)}" target="_blank" rel="noopener">${card.raw_guide.source_url.includes("/console/") ? "Read the set page" : "Read the page"}</a>.` : ""}${card.marketplace_price ? ` The marketplace row for this printing carries ${money(card.marketplace_price)} on ${esc(card.marketplace_date)}, which is the other printing's price.` : ""}</p>` : ""}
            ${card.raw_refusal ? `<p class="tiny" style="margin-top:8px;max-width:62ch"><b>Raw price refused for the grading plan.</b> ${esc(card.raw_refusal)}.</p>` : ""}
            ${card.observed_measure === "guide" && card.marketplace_price ? `<p class="tiny" style="margin-top:6px;max-width:62ch">The 30 and 90 print changes and the print counts below describe the marketplace series, not this guide value.</p>` : ""}
            <div class="stat-row">
              <div class="stat"><p class="stat__label">30 prints</p><p class="stat__value">${pct(m.change30)}</p></div>
              <div class="stat"><p class="stat__label">90 prints</p><p class="stat__value">${pct(m.change90)}</p></div>
              <div class="stat"><p class="stat__label">Prints (90d)</p><p class="stat__value">${num(m.prints90)}</p></div>
            </div>
            <div class="detail-actions">
              <button class="btn btn--primary btn--sm" data-watch="${esc(card.card_key)}"><span data-watch-label>${S.isWatched(card.card_key) ? "Saved to watchlist" : "Add to watchlist"}</span> ${heart}</button>
              <button class="btn btn--ghost btn--sm" data-own="${esc(card.card_key)}" data-owned="${card.owned ? "1" : "0"}">${card.owned ? "In my cards" : "I own this"}</button>
              <span class="demo-note" style="align-self:center">${headline || real
                ? "Observed price · no score"
                : "No price observed for this printing yet"}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    ${variants.length > 1 ? `
    <section class="section section--tight">
      <div class="wrap">
        <div class="panel reveal variant-panel">
          <div class="panel__head"><h2 class="panel__title">Variants and prices</h2><span class="demo-note">${num(variants.length)} printings of this card</span></div>
          <p class="tiny" style="margin-top:0">Each printing is a separate card with its own observed price. A guide value is marked, not a sale. Select a printing to open it.</p>
          <div class="variant-grid">
            ${variants.map((variant) => {
              const current = variant.card_key === card.card_key;
              const hasPrice = variant.observed_price !== null && variant.observed_price !== undefined;
              const measure = variant.observed_measure === "guide"
                ? ` <span class="muted" style="font-size:11px">guide</span>`
                : variant.observed_measure === "trend"
                  ? ` <span class="muted" style="font-size:11px">trend</span>`
                  : "";
              const change = variant.observed_change30 === null || variant.observed_change30 === undefined
                ? ""
                : ` · <span class="${Number(variant.observed_change30) >= 0 ? "pos" : "neg"}">${pct(variant.observed_change30)} 30d</span>`;
              const when = variant.observed_date ? ` · ${esc(variant.observed_date)}` : "";
              return `<a class="variant-option ${current ? "is-current" : ""}" href="#/card/${encodeURIComponent(variant.card_key)}"${current ? ' aria-current="page"' : ""}>
                <span class="variant-option__head"><b>${esc(S.variantLabel(variant.variant) || "Printing")}</b>${current ? `<span class="chip variant-option__tag">Current</span>` : ""}</span>
                <span class="variant-option__price">${hasPrice ? `${moneyIn(variant.observed_price, variant.observed_currency || "USD")}${measure}` : "—"}</span>
                <span class="variant-option__meta">${hasPrice ? `Observed${when}${change}` : "No price observed yet"}</span>
              </a>`;
            }).join("")}
          </div>
        </div>
      </div>
    </section>` : ""}

    <section class="section section--tight">
      <div class="wrap">
        <div class="why-head reveal">
          <p class="eyebrow eyebrow--accent">At a glance</p>
          <h2 class="section-title">The numbers that matter.</h2>
          <p class="section-sub">Observed price and prints. The full case and its limits are below.</p>
        </div>

        <div class="quick-facts reveal">
          <div class="quick-fact"><span>Price</span><b>${m.priced ? moneyIn(m.price, m.currency) : "—"}</b><small>${observedOn ? `observed ${esc(observedOn)}` : "no price yet"}</small></div>
          <div class="quick-fact"><span>30 prints</span><b class="${chg30 === null ? "" : chg30 >= 0 ? "pos" : "neg"}">${chg30 === null ? "—" : pct(chg30)}</b><small>price change</small></div>
          <div class="quick-fact"><span>90 prints</span><b class="${m.change90 === null ? "" : m.change90 >= 0 ? "pos" : "neg"}">${pct(m.change90)}</b><small>price change</small></div>
          <div class="quick-fact"><span>Prints · 90 days</span><b>${num(m.prints90)}</b><small>marketplace updates</small></div>
        </div>

        <details class="note-fold reveal" style="margin-top:14px">
          <summary>Full case and limits</summary>
          <div class="note-fold__body">
            <div class="why-grid" style="margin-top:2px">
              <div class="panel why-main">
                <ol class="why-list">
                  ${dataPoints(card, card.signals).map((point, index) => `
                    <li>
                      <span class="why-num">${String(index + 1).padStart(2, "0")}</span>
                      <div>
                        <h3 class="why-label">${esc(point.label)}</h3>
                        <p class="why-text">${point.text}</p>
                      </div>
                    </li>`).join("")}
                </ol>
                <div class="why-facts">
                  <div class="fact"><span>Last observation</span><b>${esc(card.observed_date || "—")}</b></div>
                  <div class="fact"><span>Prints, last 90 days</span><b>${num(m.prints90)}</b></div>
                  <div class="fact"><span>Nearest support</span><b>${sigLevel("support")}</b></div>
                  <div class="fact"><span>Nearest resistance</span><b>${sigLevel("resistance")}</b></div>
                </div>
              </div>
              <aside class="panel why-risk">
                <div class="panel__head"><h2 class="panel__title">What would make this wrong</h2></div>
                <ul class="risk-list">
                  ${caveats(card, card.signals).map((item) => `<li><b>${esc(item.label)}</b><span>${item.text}</span></li>`).join("")}
                </ul>
                <p class="risk-foot">These are limits of the evidence, not a verdict. No score is built.</p>
              </aside>
            </div>
          </div>
        </details>

        <div class="detail-grid detail-grid--chart" style="margin-top:18px">
          <div class="panel chart-card reveal">
            <div class="chart-top">
              <div>
                <h2 class="panel__title">Price history</h2>
                <p class="tiny" style="margin-top:4px">${hasObs
                  ? `${num(points.length)} print${points.length === 1 ? "" : "s"} · ${esc(series.currency || "USD")} · ${esc(series.source_id)} · ${esc(series.first_date)} to ${esc(series.last_date)} · last print ${esc(series.last_print || series.last_date)}${real ? "" : " · one point cannot make a line"}`
                  : "No mapped price series for this printing yet, so no line is drawn."}</p>
              </div>
              <div class="chart-ranges">
                ${[30, 90, 365, 0].map((range) => `<button class="chart-range ${days === range ? "is-on" : ""}" data-range="${range}">${range === 0 ? "All" : range === 365 ? "1Y" : `${range}D`}</button>`).join("")}
              </div>
            </div>
            <div style="position:relative" data-chart-wrap>
              ${real
                ? chart(values)
                : `<p class="tiny" style="padding:40px 0">${hasObs ? "One observation is not a history: a line needs at least two prints, so none is drawn." : "No observed price history for this printing yet. Nothing is drawn, because there is nothing to draw."}</p>`}
              ${real ? `<div class="chart-axis" aria-hidden="true">
                <span style="top:4px">${money(Math.max(...values))}</span>
                <span style="top:50%">${money((Math.max(...values) + Math.min(...values)) / 2)}</span>
                <span style="top:calc(100% - 4px)">${money(Math.min(...values))}</span>
              </div>` : ""}
              <div class="chart-tip" data-chart-tip></div>
            </div>
            <div class="chart-meta">
              <span>${hasObs ? `last print ${esc(series.last_print || points[points.length - 1].observed || points[points.length - 1].date)}` : "no observed series"}</span>
              <span>30 prints ${sigPct("change_30")}</span>
              <span>90 prints ${sigPct("change_90")}</span>
              <span>max drawdown ${sigPct("drawdown_90")}</span>
            </div>
          </div>

          <div class="panel reveal" data-delay="1">
            <div class="panel__head"><h2 class="panel__title">Raw versus graded</h2><span class="demo-note">${graded.count ? `${num(graded.count)} sale${graded.count === 1 ? "" : "s"}` : quoteRefusal ? "Guide value refused" : guideQuotes.length ? `${num(guideQuotes.length)} guide value${guideQuotes.length === 1 ? "" : "s"}` : "No graded prices"}</span></div>
            <p class="tiny" style="margin-top:10px">
              Raw ${m.priced ? `<b>${moneyIn(m.price, m.currency)}</b>${m.currency !== "USD" ? ` <span class="muted">${esc(m.currency)}${m.measure === "trend" ? " trend" : ""}</span>` : ""}${observedOn ? ` · observed ${esc(observedOn)}` : ""}` : "no observed price for this printing"}
            </p>
            <p class="tiny" style="margin-top:10px">
              ${pop
                ? `<b>Chance of a 10: ${(Number(pop.rate) * 100).toFixed(1)}%</b> · ${num(pop.ten_count)} of ${num(pop.graded_total)} graded copies of this card were 10s. <a href="${esc(pop.source_url || "")}" target="_blank" rel="noopener">${esc(pop.source)}</a> · read ${esc(pop.read_on)}.${spec ? ` PSA spec ${esc(spec.spec_id)}.` : ""} A population rate, not your card's odds.`
                : gem
                  ? `<b>Chance of a 10: ${(Number(gem.rate) * 100).toFixed(1)}%</b> · set rate: ${num(gem.ten_count)} of ${num(gem.graded_total)} graded copies in ${esc(gem.set_name || card.set_name || card.set_id)} were 10s. <a href="${esc(gem.source_url)}" target="_blank" rel="noopener">${esc(gem.source)}</a> · as of ${esc(gem.observed_on)}. A set rate, not this card's odds.`
                  : `No PSA 10 rate is stored for ${esc(card.set_name || card.set_id)}. My cards uses 30% for this card and labels it an assumption.`}
            </p>
            <details style="margin-top:10px">
              <summary class="tiny" style="cursor:pointer">${spec ? `PSA spec ${esc(spec.spec_id)} chosen — pick another` : "Pick the PSA spec for this card"}</summary>
              <p class="tiny" style="margin-top:8px">PSA files some vintage cards without a collector number, and several specifications can fit one card. The list comes from PSA through CompsAPI (one request). Nothing changes until you press <b>Use this spec</b>.</p>
              <button class="btn btn--ghost btn--sm" data-spec-find="${esc(card.card_key)}">Find PSA specs</button>
              <div data-spec-list></div>
            </details>
            <details class="note-fold" style="margin-top:12px"><summary>Sales, guide values and grading costs</summary><div class="note-fold__body">
            ${quoteRefusal ? `<p class="tiny" style="margin-top:10px"><b>Why there is no guide value.</b> ${esc(quoteRefusal.detail)} Read ${esc(quoteRefusal.attempted_on)}${quoteRefusal.search_url ? ` (<a href="${esc(quoteRefusal.search_url)}" target="_blank" rel="noopener">search page</a>)` : ""}. The next pass tries again; nothing is estimated in the meantime.</p>` : ""}
            ${graded.count || guideQuotes.length ? `
              ${graded.count ? `<p class="tiny" style="margin-top:10px">Graded, from sold listings: one row per grader and grade. Each sale has its own date and source; the median is arithmetic on those rows, not a valuation.</p>` : ""}
              ${graded.count ? `<table class="rtable" style="margin-top:12px">
                <thead><tr><th>Slab</th><th class="num">Sales</th><th class="num">Median</th><th class="num">Low</th><th class="num">High</th><th class="num">Last sold</th></tr></thead>
                <tbody>${graded.grades.map((g) => `<tr>
                  <td>${esc(g.grading_company)} ${Number.isInteger(g.grade) ? g.grade : g.grade.toFixed(1)}</td>
                  <td class="num">${num(g.count)}</td>
                  <td class="num">${g.median === null ? "—" : moneyIn(g.median, g.currency)}</td>
                  <td class="num">${moneyIn(g.low, g.currency)}</td>
                  <td class="num">${moneyIn(g.high, g.currency)}</td>
                  <td class="num">${esc(g.last_sold)}</td>
                </tr>`).join("")}</tbody>
              </table>
              <p class="tiny" style="margin-top:10px">Two currencies are never added together, and a grade with no sale is left out rather than filled from the grade beside it.</p>` : ""}
              ${guideQuotes.length ? `
                <p class="tiny" style="margin-top:12px"><b>Guide values</b> · read ${esc(guideQuotes[0].observed_on)} · ${esc(guideQuotes[0].source_id === "pricecharting_web" ? "PriceCharting" : guideQuotes[0].source_id)}. These are a price guide's current value for a grade, not sales. A sale always wins over a guide value for the same grade.</p>
                <table class="rtable" style="margin-top:8px">
                  <thead><tr><th>Grade</th><th class="num">Guide value</th><th class="num">Read</th></tr></thead>
                  <tbody>${guideQuotes.map((q) => `<tr>
                    <td>${esc(q.label)}</td>
                    <td class="num">${moneyIn(q.value, q.currency)}</td>
                    <td class="num">${esc(q.observed_on)}</td>
                  </tr>`).join("")}</tbody>
                </table>
                ${guidePages.map((q) => `<p class="tiny" style="margin-top:8px">Page read: <a href="${esc(q.source_url)}" target="_blank" rel="noopener">${esc(q.source_url.replace(/^https?:\/\/[^/]+\/(?:game\/)?/, ""))}</a>. ${sourceNote(q)}</p>`).join("")}
                ${!guideQuotes[0].picked_by && guideQuotes[0].page_check ? pageCheckLine(guideQuotes[0], card) : ""}
              ` : ""}
              ${missingPostageFor(grading).map((company) => postageBox(company, null, "card", true)).join("")}
              ${grading.ladders.map((lad) => `
                <div style="margin-top:16px;border-top:1px solid var(--line);padding-top:12px">
                  <p class="tiny"><b>${esc(lad.company)} · ${esc(lad.tier)}</b> · ${money(lad.fee)} fee + ${lad.ship_out === null ? `postage to ${esc(lad.company)} not recorded` : `${money(lad.ship_out)} to ${esc(lad.company)}`} + ${lad.ship_return === null ? "return postage not recorded" : `${money(lad.ship_return)} back`} + ${money(lad.supplies)} supplies = <b>${money(lad.cost)}</b> to grade one card · fee verified ${esc(lad.fee_verified)}${lad.turnaround_days_max ? ` · up to ${num(lad.turnaround_days_max)} days` : ""}</p>
                  <p class="tiny">${postageLine(lad.company, lad.postage)}</p>
                  <table class="rtable" style="margin-top:8px">
                    <thead><tr><th>Grade</th><th class="num">Sales</th><th class="num">Sale median</th><th class="num">Net after fees</th><th class="num">vs selling raw</th></tr></thead>
                    <tbody>${lad.rows.map((row) => `<tr>
                      <td>${esc(row.label)}${row.basis === "guide" ? ' <span class="muted">· guide</span>' : ""}${lad.break_even_grade !== null && row.grade === lad.break_even_grade ? ' <span class="muted">· break-even</span>' : ""}</td>
                      <td class="num">${row.basis === "guide" ? "—" : num(row.sales)}</td>
                      <td class="num">${money(row.median)}${row.basis === "guide" ? ' <span class="muted">guide</span>' : ""}</td>
                      <td class="num">${money(row.net)}</td>
                      <td class="num ${row.profit >= 0 ? "pos" : "neg"}">${row.profit >= 0 ? "+" : "−"}${money(Math.abs(row.profit))}</td>
                    </tr>`).join("")}</tbody>
                  </table>
                  <p class="tiny" style="margin-top:8px">Break-even grade: <b>${lad.break_even_grade === null ? "none at these fees" : `${esc(lad.company)} ${esc(String(lad.break_even_grade))}`}</b>${lad.break_even_grade === null ? " — no grade with a sale covers the fee, the postage and what the raw card sells for." : "."}</p>
                  ${lad.refusals.map((line) => `<p class="tiny">${esc(line)}</p>`).join("")}
                </div>
              `).join("")}
              ${grading.refusals.map((line) => `<p class="tiny" style="margin-top:10px">${esc(line)}.</p>`).join("")}
              ${grading.assumptions ? `<p class="tiny" style="margin-top:10px">Selling is assumed to cost ${(grading.assumptions.sell_fee_pct * 100).toFixed(2)}% + ${money(grading.assumptions.sell_fee_fixed)} and ${money(grading.assumptions.ship_graded)} postage on a slab (${money(grading.assumptions.ship_raw)} on a raw card). Upcharge risk, insurance and grade odds are not modelled here.</p>` : ""}
            ` : `
              ${quoteRefusal ? "" : `<p class="tiny" style="margin-top:10px">No graded sale or guide value is stored for this card yet, so there is nothing to set beside that raw price. Run <code>scripts/fetch_graded_quotes.py</code> to read the grade values, or import a CSV of sold slabs you own; nothing is estimated in the meantime.</p>`}
              <a class="btn btn--ghost btn--sm" style="margin-top:16px" href="#/grading">What the calculator would need ${arrow}</a>
            `}
            </div></details>
          </div>
        </div>

        <details class="adv reveal" style="margin-top:18px">
          <summary>
            <span class="adv__title">Advanced analysis<span class="adv__hint">RSI 14 · MACD · moving averages · Bollinger bands · support and resistance</span></span>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
          </summary>
          <div class="adv__body">
            ${[
              ["SMA 20", sigMoney("sma_20"), sigPrints("sma_20")],
              ["SMA 50", sigMoney("sma_50"), sigPrints("sma_50")],
              ["RSI 14", sigNum("rsi_14"), sigPrints("rsi_14")],
              ["MACD", sigNum("macd", 2), sigPrints("macd")],
              ["Bollinger 20 upper", sigMoney("bands_20", "upper"), ""],
              ["Bollinger 20 lower", sigMoney("bands_20", "lower"), ""],
              ["Position in band", sigValue("bands_20", "position") === null ? "—" : `${Math.round(sigValue("bands_20", "position"))}%`, ""],
              ["Support", sigLevel("support"), ""],
              ["Resistance", sigLevel("resistance"), ""],
              ["Volatility (per print)", sigPct("volatility_30"), sigPrints("volatility_30")],
              ["Max drawdown 90d", sigPct("drawdown_90"), sigPrints("drawdown_90")],
              ["30 prints change", sigPct("change_30"), sigPrints("change_30")],
              ["90 prints change", sigPct("change_90"), sigPrints("change_90")],
              ["Position in 365d range", sigValue("range_365", "value") === null ? "—" : `${Math.round(sigValue("range_365", "value") * 100)}%`, sigPrints("range_365")],
            ].map(([label, value, note]) => `<div class="stat"><p class="stat__label">${label}${note ? ` <span class="muted" style="font-weight:400">· ${note}</span>` : ""}</p><p class="stat__value">${value}</p></div>`).join("")}
            <p class="adv__note">${sig
              ? `Computed by the API on the observation grid: each indicator reads this card's ${num(sig.grid.n_points)} observed prints, never the ${num(sig.grid.n_calendar)} calendar days the chart fills in. Below an indicator's minimum print count the value is an em dash, not zero, and a "weak" level means fewer than three touches or less than sixty days behind it. Volume is not shown: no free source reports units.`
              : "No mapped price series for this printing, so there is nothing to measure."}</p>
          </div>
        </details>
      </div>
    </section>

    ${forecastPanel(card.forecast)}

    <section class="section section--tight">
      <div class="wrap">
        <div class="section-head"><div class="section-head__text"><p class="eyebrow">Comparables</p><h2 class="section-title">Similar cards</h2></div></div>
        <div class="grid-cards">
          ${comparables.slice(0, 5).map((other) => cardTile(other)).join("")}
        </div>
      </div>
    </section>

    <section class="section section--tight section--hair">
      <div class="wrap">
        <div class="detail-grid">
          <div class="panel">
            <div class="panel__head"><h2 class="panel__title">Marketplace listings</h2><span class="demo-note">Not connected</span></div>
            <div class="kv"><span>TCGplayer</span><b>${real ? `${esc(series.source_id)} · ${esc(series.printing || "default")}` : "no mapped product"}</b></div>
            <div class="kv"><span>Cardmarket</span><b>EUR guide · separate series</b></div>
            <p class="tiny" style="margin-top:10px">No live listing depth. Asking prices are not sales, so none are shown.</p>
          </div>
          <div class="panel">
            <div class="panel__head"><h2 class="panel__title">Prediction history</h2><span class="demo-note">Not built</span></div>
            <p class="tiny" style="margin-top:8px">No past calls are stored yet, so there is no history to show.</p>
          </div>
        </div>
      </div>
    </section>
  </div>`;
}

// ── the case (card page) ────────────────────────────────────────────────────

// The card page's reasoning, built only from the observation grid's own numbers. Each
// line names the window it covers; a card with no price gets one sentence saying so
// instead of four claims about a price it does not have.
function dataPoints(card, sig) {
  if (!sig) {
    return [{
      label: "No observed price",
      text: "No marketplace printing is mapped to this card yet, so it has no price, no change and no chart. The catalogue record is real; the price is missing.",
    }];
  }
  const points = [];
  points.push({
    label: "What it costs",
    text: `${money(sig.last)} on ${sig.grid.last}, from ${num(sig.grid.n_points)} observed prints since ${sig.grid.first}. That is TCGplayer's own daily aggregate, not a sale this desk saw.`,
  });
  const c30 = sig.change_30, c90 = sig.change_90;
  points.push({
    label: "How it moved",
    text: c90.value === null
      ? `Too short a history for a 90-print change yet (${num(sig.grid.n_points)} prints). The 30-print change is ${c30.value === null ? "not available either" : pct(c30.value) + " spanning " + num(c30.span_days) + " days"}.`
      : `${pct(c90.value)} across 90 prints (${num(c90.span_days)} days, ${c90.from.date} to ${c90.to.date}); the 30-print change is ${pct(c30.value)}.`,
  });
  const range = sig.range_365;
  points.push({
    label: "Where it sits",
    text: range.value === null
      ? "Not enough prints inside a year to place it in a range."
      : `${Math.round(range.value * 100)}% of the way from its 365-day low (${money(range.low)}) to its high (${money(range.high)}), ${Math.abs(range.distance_from_high).toFixed(1)}% below that high.`,
  });
  points.push({
    label: "How well attested",
    text: `${num(sig.prints_90d.prints)} prints in the last 90 days, median gap ${num(sig.prints_90d.median_gap_days)} days, ${num(sig.prints_90d.distinct_prices)} distinct prices. Volume is not shown because no free source reports units.`,
  });
  return points;
}

// What would make this reading wrong, stated from the data rather than from a model.
// Each one is checkable against the same bars the chart draws.
function caveats(card, sig) {
  const items = [];
  if (!sig) {
    return [{ label: "No price to be wrong about", text: "Nothing is mapped to this card yet, so there is no claim on this page to check." }];
  }
  items.push({
    label: "This is an aggregate, not a sale",
    text: "TCGplayer's market value is built from recent sales and can sit at one value for weeks. It does not prove anyone paid this for a copy today.",
  });
  const short = sig.change_90.value === null;
  const span = short ? sig.change_30.span_days : sig.change_90.span_days;
  const prints = short ? sig.change_30.n_obs : sig.change_90.n_obs;
  items.push({
    label: "The window is prints, not a fixed period",
    text: short
      ? `There are not 90 prints yet. The longest change here is measured across ${num(prints)} print${prints === 1 ? "" : "s"} spanning ${num(span)} day${span === 1 ? "" : "s"}, so it covers a shorter window than the label implies.`
      : `Each change is measured across ${num(prints)} prints spanning ${num(span)} days. A card that republishes rarely covers a different stretch of calendar time for the same "90 prints".`,
  });
  items.push({
    label: "The printing could be the wrong one",
    text: `The price follows one product id the mapper chose: ${esc(sig.grid.currency)} ${money(sig.last)} from ${num(sig.grid.n_points)} bars. If that id is a different printing, the number belongs to another card.`,
  });
  items.push({
    label: "No volume, no units",
    text: "No free source reports how many copies changed hands, so nothing here can tell you whether the price is tradeable at the size you want.",
  });
  return items;
}

// Re-express the headline on a different observation of the same printing, so the hero
// price and the end of the chart quote the same bar. Only the price moves: there is no
// other field on a metric that a factor could honestly scale.
function scaleMoney(metrics, factor) {
  if (!Number.isFinite(factor) || factor <= 0 || !metrics.price) return metrics;
  return { ...metrics, price: Math.round(metrics.price * factor * 100) / 100 };
}

function hashHue(key) {
  let h = 0;
  for (let i = 0; i < key.length; i += 1) h = (h * 31 + key.charCodeAt(i)) % 360;
  const palette = [255, 212, 268, 158, 30, 200];
  return palette[h % palette.length];
}

export function aboutPage() {
  return `
  <div class="page">
    <div class="wrap page-head">
      <p class="eyebrow">About</p>
      <h1 class="page-title">Real numbers, clearly sourced.</h1>
      <p class="page-sub">CardSignal is a local Pokémon card catalogue. It shows observed prices and a back-tested 90-day forecast. Missing data stays missing.</p>
    </div>
    <div class="wrap detail-grid">
      <div class="panel">
        <div class="panel__head"><h2 class="panel__title">What is real</h2></div>
        <ul class="why">
          <li><b>Cards and art.</b> From the imported TCGdex catalogue.</li>
          <li><b>Prices.</b> Daily TCGplayer USD prices where a printing is mapped. EUR guide values from Cardmarket stay separate.</li>
          <li><b>Charts.</b> Drawn from stored daily bars. No line without at least two prints.</li>
          <li><b>Grading.</b> <a href="#/grading">Grade for profit</a> uses guide values, slab sales, fees and postage. Missing inputs stay unranked.</li>
          <li><b>My cards.</b> Mark a card with <b>I own this</b> to compare grading with selling raw. <a href="#/collection">My cards</a> shows the result.</li>
          <li><b>Forecast.</b> A 90-day rise or sink model from past market movement. A call shows only when that direction beat the base rate on unseen cards.</li>
          <li><b>Ask AI.</b> A local model answers from stored rows only. Numbers in an answer are checked against those rows before the answer is shown.</li>
          <li><b>Not built.</b> Scores, news and creators are not connected, so they are not shown.</li>
        </ul>
      </div>
      <div class="panel">
        <div class="panel__head"><h2 class="panel__title">What we never do</h2></div>
        <ul class="why">
          <li><b>Invent a number.</b> A missing value stays missing, with a reason.</li>
          <li><b>Call a set rate your odds.</b> PSA population data describes the cards people sent in.</li>
          <li><b>Call a guide value a sale.</b> Guide values are labelled on every page.</li>
          <li><b>Promise a return.</b> Card markets are illiquid and prices are aggregates.</li>
        </ul>
      </div>
    </div>
  </div>`;
}
