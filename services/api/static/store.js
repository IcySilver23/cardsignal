// Data layer for the discovery site.
//
// Every number here is either read from the API (catalogue fields, observed prices,
// computed indicators) or computed from one by arithmetic. Nothing is seeded, sampled
// or simulated: a card without an observation has no price, and a field that would
// need a model is null, which the page renders as an em dash.
//
// Writes (watch list, alert rules, holdings, postage, PSA spec) go to the local
// API and the database. This file only caches what a read returned.

const API = "/api/v1";

const cache = {
  showcase: null,
  cards: new Map(),
  series: new Map(),
  catalogue: new Map(),
  worth: new Map(),
  buy: new Map(),
  holdings: new Map(),
  watchlist: null,
  alerts: null,
  status: null,
};

async function getJSON(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`${path} → HTTP ${response.status}`);
  return response.json();
}

// ── live reads ──────────────────────────────────────────────────────────────

export async function showcase(limit = 140) {
  if (!cache.showcase) {
    const body = await getJSON(`${API}/cards/showcase?limit=${limit}`);
    cache.showcase = body.results.filter((card) => card.image_url);
  }
  return cache.showcase;
}

// The biggest clean 90-print gains across the whole catalogue, with the rule that
// chose them. Never cached: the ranking belongs to the newest card_signal rows.
export async function movers(limit = 3) {
  return getJSON(`${API}/cards/movers?limit=${limit}`);
}

// One page of the whole catalogue. `limit: 0` asks for the counts only, which is how
// a page header says how many cards exist without fetching a page it will not show.
export async function catalogue({ offset = 0, limit = 60, filter = "all", order = "change" } = {}) {
  const token = `${offset}|${limit}|${filter}|${order}`;
  if (!cache.catalogue.has(token)) {
    const query = `offset=${offset}&limit=${limit}&filter=${encodeURIComponent(filter)}&order=${encodeURIComponent(order)}`;
    cache.catalogue.set(token, await getJSON(`${API}/cards?${query}`));
  }
  return cache.catalogue.get(token);
}

export async function card(key) {
  if (!cache.cards.has(key)) {
    cache.cards.set(key, await getJSON(`${API}/cards/${encodeURIComponent(key)}`));
  }
  return cache.cards.get(key);
}

export async function series(key, days = 0) {
  const token = `${key}|${days}`;
  if (!cache.series.has(token)) {
    cache.series.set(token, await getJSON(`${API}/market/${encodeURIComponent(key)}/series?days=${days}`));
  }
  return cache.series.get(token);
}

// The "worth grading" list: cards with a PSA 10 guide value and a raw USD price, ranked
// by the gap. `days` is the age limit on the raw price (0 = no limit), so each rule keeps
// its own cached copy — switching the rule must not show the previous rule's rows.
export async function worthGrading(days = 30, limit = 120, maxRaw = null) {
  const cap = maxRaw === null || maxRaw === undefined || maxRaw === "" ? 0 : Number(maxRaw);
  const token = `${days}|${cap}`;
  if (!cache.worth.has(token)) {
    const capQuery = cap > 0 ? `&max_raw=${encodeURIComponent(cap)}` : "";
    cache.worth.set(
      token,
      await getJSON(`${API}/grading/worth?limit=${limit}&fresh_days=${days}${capQuery}`),
    );
  }
  return cache.worth.get(token);
}

// The buy list: cards near the bottom of their 365-day range that still trade, under a
// budget. Each budget keeps its own cached answer, so switching the chip cannot show the
// previous budget's rows under the new one.
export async function buy(budget = 100, limit = 120) {
  const token = `${budget}|${limit}`;
  if (!cache.buy.has(token)) {
    cache.buy.set(token, await getJSON(`${API}/buy?budget=${budget}&limit=${limit}`));
  }
  return cache.buy.get(token);
}

// The 90-day direction model: its back-test, gate and counts, and the cards it calls
// to rise or sink. No cache: the model changes only when the nightly job runs, and a
// fresh read after that job is what the page should show.
export async function forecast() {
  return getJSON(`${API}/forecast`);
}

export async function forecastCards(direction = "rise", limit = 60, offset = 0) {
  return getJSON(`${API}/forecast/cards?direction=${encodeURIComponent(direction)}&limit=${limit}&offset=${offset}`);
}

// Your cards, each with a grade-or-sell plan. With no chance, each card uses the observed
// PSA 10 rate of its set; with one, that figure replaces every row's rate. Each case keeps
// its own cached answer. Every call clears the cache first: the plans are arithmetic on a
// guide value that a read can change.
export async function holdings(chance = null) {
  const token = chance === null || chance === undefined ? "auto" : Number(chance).toFixed(2);
  if (!cache.holdings.has(token)) {
    const path = token === "auto" ? `${API}/holdings` : `${API}/holdings?chance=${token}`;
    cache.holdings.set(token, await getJSON(path));
  }
  return cache.holdings.get(token);
}

// Mark a card as owned, or stop counting it. One of the site's two writes (the other is
// the PSA spec you pick on a card page), and it goes to the database so the collection
// survives a new browser and a cleared cache.
export async function setOwned(cardKey, owned) {
  const response = await fetch(
    owned ? `${API}/holdings` : `${API}/holdings/${encodeURIComponent(cardKey)}`,
    owned
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ card_key: cardKey }) }
      : { method: "DELETE" },
  );
  if (!response.ok) throw new Error(`${owned ? "add" : "remove"} failed: HTTP ${response.status}`);
  cache.holdings.clear();
  cache.cards.delete(cardKey);
  return response.json();
}

// Restore cards from an uploaded backup file. The server merges them with the current
// collection and saves the automatic backup. Cached pages are cleared so owned markers
// and plans show the restored cards.
export async function restoreHoldings(payload) {
  const holdings = Array.isArray(payload?.holdings) ? payload.holdings : null;
  if (!holdings) throw new Error("That file is not a CardSignal collection backup.");
  const response = await fetch(`${API}/holdings/restore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ holdings }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof body.detail === "string"
      ? body.detail
      : "That file is not a CardSignal collection backup.";
    throw new Error(detail);
  }
  cache.holdings.clear();
  cache.cards.clear();
  return body;
}

// The postage you pay to send a card to the grader. Neither company publishes it, so it is
// your own figure, stored with the day you set it. Saving it clears the cached plans:
// every verdict that left the leg out includes it the next time a page reads them.
export async function setPostage(company, toGrader) {
  const response = await fetch(`${API}/grading/postage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ company, to_grader: Number(toGrader) }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `HTTP ${response.status}`);
  }
  cache.holdings.clear();
  cache.worth.clear();
  cache.cards.clear();
  return response.json();
}

// The PSA spec candidates for one card. One request to CompsAPI, so the page asks only
// when the owner presses the button.
export async function psaSpecs(cardKey) {
  return getJSON(`${API}/cards/${encodeURIComponent(cardKey)}/psa-specs`);
}

// Store the spec the owner picked. The server reads the spec back from PSA before it
// saves it, and the rate is stored with it, so the card page shows it at once.
export async function chooseSpec(cardKey, specId, label) {
  const response = await fetch(`${API}/cards/${encodeURIComponent(cardKey)}/psa-spec`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ spec_id: specId, label }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `choose spec failed: HTTP ${response.status}`);
  cache.cards.delete(cardKey);
  cache.holdings.clear();
  return body;
}

export async function search(query, limit = 8) {
  const body = await getJSON(`${API}/cards/search?q=${encodeURIComponent(query)}&limit=${limit}`);
  return body;
}

// One question for the local model. The server sends back the answer, whether its
// numbers matched the stored rows, and the cards those rows came from.
export async function ask(question) {
  const response = await fetch(`${API}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Ask AI failed: HTTP ${response.status}`);
  return body;
}

export async function loadStatus() {
  if (!cache.status) cache.status = await getJSON(`${API}/system/status`);
  return cache.status;
}

// ── formatting ──────────────────────────────────────────────────────────────

export const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

const missing = (value) => value === null || value === undefined || !Number.isFinite(Number(value));

const CURRENCY_SYMBOL = { USD: "$", EUR: "€" };

// A missing number renders as an em dash. Never as $0.00, which reads as a price.
// The symbol follows the price's own currency: Cardmarket quotes EUR, and a euro
// value drawn with a dollar sign would show a number nobody observed.
export const moneyIn = (value, currency = "USD", digits = 2) => {
  if (missing(value)) return "—";
  const code = String(currency || "USD").toUpperCase();
  const symbol = CURRENCY_SYMBOL[code] || `${code} `;
  return `${symbol}${Number(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
};

export const money = (value, digits = 2) => moneyIn(value, "USD", digits);

export const fmt = (value, currency = "USD") => moneyIn(value, currency);

export const compact = (value) => {
  if (missing(value)) return "—";
  const n = Number(value);
  if (n >= 1e6) return `$${(n / 1e6).toFixed(1)}m`;
  if (n >= 1e4) return `$${(n / 1e3).toFixed(0)}k`;
  if (n >= 1e3) return `$${(n / 1e3).toFixed(1)}k`;
  return money(n, n < 10 ? 2 : 0);
};

export const num = (value) =>
  missing(value) ? "—" : Number(value).toLocaleString("en-US");

export const pct = (value, digits = 1) =>
  missing(value) ? "—" : `${value >= 0 ? "+" : ""}${Number(value).toFixed(digits)}%`;

export function art(card, large = false) {
  return (large ? card.image_url_large : card.image_url) || card.image_url || card.image_url_large || "";
}

const VARIANT_LABELS = {
  normal: "Normal",
  holofoil: "Holo",
  reverse_holofoil: "Reverse Holo",
  first_edition_normal: "1st Edition",
  first_edition_holofoil: "1st Edition Holo",
};

export function variantLabel(variant) {
  const value = String(variant || "").toLowerCase();
  if (!value) return "";
  if (VARIANT_LABELS[value]) return VARIANT_LABELS[value];
  return value.replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function setLine(card) {
  const variant = card.variant && card.variant !== "normal" ? ` · ${variantLabel(card.variant)}` : "";
  return `${card.set_name || card.set_id} · ${card.local_id}${card.rarity ? ` · ${card.rarity}` : ""}${variant}`;
}

// ── observed numbers ────────────────────────────────────────────────────────

const metricsByKey = new Map();

export function metrics(card) {
  // The observed price is part of the cache key: the same card reaches this function
  // from a lean search row (no price) and from a priced catalogue row, and the priced
  // one has to win rather than inherit the unpriced result computed first.
  const observed = Number(card?.observed_price);
  const priced = Number.isFinite(observed) && observed > 0;
  const key = `${card?.card_key || "unknown"}|${priced ? observed : ""}`;
  if (metricsByKey.has(key)) return metricsByKey.get(key);

  // Nothing here is invented. A card with no observed bar has no price, and a field
  // that would need a model (score, risk, liquidity, mentions, graded value) is null
  // until that model exists — an em dash on the page, never a plausible number.
  const change30 = card?.observed_change30 === null || card?.observed_change30 === undefined
    ? null
    : Math.round(Number(card.observed_change30) * 10) / 10;
  const change90 = card?.change_90 === null || card?.change_90 === undefined
    ? null
    : Math.round(Number(card.change_90) * 10) / 10;

  const value = {
    priced,
    price: priced ? Math.round(observed * 100) / 100 : null,
    currency: card?.observed_currency || "USD",
    // Which field the price came from: TCGplayer's market value, or Cardmarket's
    // average, or its trend where that source publishes no average for the product.
    measure: card?.observed_measure || null,
    observedDate: card?.observed_date || null,
    change30: Number.isFinite(change30) ? change30 : null,
    change90: Number.isFinite(change90) ? change90 : null,
    // Number(null) is 0, so the null check has to come first or "not measured"
    // renders as a measured zero.
    prints90: card?.prints_90 === null || card?.prints_90 === undefined ? null : Number(card.prints_90),
  };

  metricsByKey.set(key, value);
  return value;
}

// Sentences built only from observations. Every claim has a number and a window
// beside it, and a card with no price says that instead of describing a move.
export function reasons(card) {
  const m = metrics(card);
  if (!m.priced) return ["No marketplace price yet."];
  const lines = [
    m.change30 === null
      ? `${fmt(m.price, m.currency)} · no 30-print change yet.`
      : `${fmt(m.price, m.currency)} · ${m.change30 >= 0 ? "up" : "down"} ${Math.abs(m.change30).toFixed(1)}% over 30 prints.`,
  ];
  if (m.change90 !== null) {
    lines.push(`${pct(m.change90)} over 90 prints · ${num(m.prints90 ?? 0)} prints in 90 days.`);
  } else if (m.prints90 !== null) {
    lines.push(`${num(m.prints90)} prints in the last 90 days.`);
  }
  return lines;
}

export function verdict(card) {
  const m = metrics(card);
  if (!m.priced) return { label: "No price yet", tone: "warn" };
  if (m.change90 === null) return { label: "Building history", tone: "" };
  if (m.change90 >= 8) return { label: `Up ${m.change90.toFixed(1)}% over 90 prints`, tone: "pos" };
  if (m.change90 <= -8) return { label: `Down ${Math.abs(m.change90).toFixed(1)}% over 90 prints`, tone: "warn" };
  return { label: "Within 8% over 90 prints", tone: "" };
}

// ── series arithmetic ───────────────────────────────────────────────────────

// The one printing to chart: the one the headline price came from. Drawing another
// printing would put a different product's line under this card's price.
export function primarySeries(payload, productId = null) {
  const entries = (payload?.series || [])
    .map((entry) => ({
      ...entry,
      points: (entry.points || []).filter((point) => point.market !== null && point.market !== undefined),
    }))
    // One observation is still an observation: the page says there is one bar and
    // cannot draw it, rather than claiming no series exists while the hero quotes it.
    .filter((entry) => entry.points.length > 0);
  if (!entries.length) return null;
  if (productId) {
    const headline = entries.find((entry) => entry.product_id === productId);
    if (headline) return headline;
  }
  return entries.find((entry) => entry.primary) || entries.sort((a, b) => b.points.length - a.points.length)[0];
}

// Percent change between the last price and the price `prints` observations before it.
// Null when the series is too short to have both ends — never a number from a guess.
export function changeOver(values, prints) {
  if (!values || values.length < 2 || prints < 1) return null;
  const start = values[values.length - 1 - prints];
  const end = values[values.length - 1];
  if (!Number.isFinite(start) || !Number.isFinite(end) || start === 0) return null;
  return Math.round(((end - start) / start) * 1000) / 10;
}

// ── watchlist and on-site alerts ────────────────────────────────────────────

// The watch list and its rules live in the local database, so they survive a new
// browser and the alerts endpoint can check them against the newest stored signal.
// The old localStorage list is moved once, if it still holds cards.
const LEGACY_WATCH_KEY = "cardsignal.watch.v1";

function legacyWatchlist() {
  try {
    if (typeof localStorage === "undefined") return [];
    const parsed = JSON.parse(localStorage.getItem(LEGACY_WATCH_KEY) || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveLegacyWatchlist(entries) {
  try {
    localStorage.setItem(LEGACY_WATCH_KEY, JSON.stringify(entries));
  } catch {
    // Private mode or a full store: the server copy is still the source of truth.
  }
}

function clearLegacyWatchlist() {
  try { localStorage.removeItem(LEGACY_WATCH_KEY); } catch { /* private mode */ }
}

export async function loadWatchlist(force = false) {
  if (!force && cache.watchlist) return cache.watchlist;
  let body = await getJSON(`${API}/watchlist`);
  const legacy = legacyWatchlist();
  if (legacy.length) {
    // Move old browser-local cards into the database. Only entries the server
    // confirms (or already holds) leave localStorage; a failed save stays there
    // for the next attempt instead of being lost.
    const present = new Set((body.results || []).map((card) => card.card_key));
    const failed = [];
    let savedAny = false;
    for (const entry of legacy) {
      const key = entry?.card_key;
      if (!key) continue; // malformed old row: not a card key, nothing to send
      if (present.has(key)) continue; // already on the server
      let saved = false;
      try {
        const response = await fetch(`${API}/watchlist`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ card_key: key }),
        });
        saved = response.ok;
      } catch {
        saved = false;
      }
      if (saved) {
        present.add(key);
        savedAny = true;
      } else {
        failed.push(entry);
      }
    }
    if (failed.length) saveLegacyWatchlist(failed);
    else clearLegacyWatchlist();
    if (savedAny) body = await getJSON(`${API}/watchlist`);
  }
  cache.watchlist = body;
  return body;
}

export function watchlist() {
  return cache.watchlist?.results || [];
}

export function isWatched(key) {
  return watchlist().some((card) => card.card_key === key);
}

export async function setWatched(cardKey, watched) {
  const response = await fetch(
    watched
      ? `${API}/watchlist`
      : `${API}/watchlist/${encodeURIComponent(cardKey)}`,
    watched
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ card_key: cardKey }),
        }
      : { method: "DELETE" },
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `${watched ? "watch" : "unwatch"} failed: HTTP ${response.status}`);
  }
  await loadWatchlist(true);
  cache.alerts = null;
  return response.json();
}

export async function addAlert(cardKey, kind, threshold) {
  const response = await fetch(`${API}/alerts`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(
      threshold === null || threshold === undefined
        ? { card_key: cardKey, kind }
        : { card_key: cardKey, kind, threshold: Number(threshold) },
    ),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `add alert failed: HTTP ${response.status}`);
  cache.watchlist = null;
  cache.alerts = null;
  return body;
}

export async function removeAlert(ruleId) {
  const response = await fetch(`${API}/alerts/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
  if (!response.ok) throw new Error(`remove alert failed: HTTP ${response.status}`);
  cache.watchlist = null;
  cache.alerts = null;
  return response.json();
}

export async function loadAlerts(force = false) {
  if (!force && cache.alerts) return cache.alerts;
  cache.alerts = await getJSON(`${API}/alerts`);
  return cache.alerts;
}

export function alertsData() {
  return cache.alerts;
}
