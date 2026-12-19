// Data layer for the public CardSignal site.
//
// The public build reads a real snapshot of the CardSignal database from ./data
// (exported by scripts/build_site_data.py). Prices, signals, quotes, grading
// ladders, forecasts and chart history are the database's own rows. Nothing is
// seeded, sampled or simulated: a card without an observation has no price, and a
// field that would need a model is null, which the page renders as an em dash.
//
// Your cards, watchlist, alert rules and postage stay in this browser's
// localStorage. They are not sent to a server. The collection backup downloads and
// restores a JSON file on this computer.

// Data lives next to the page. A local checkout has no site/data/ folder because the
// snapshot is not committed; when the page is served from one, read the live public
// snapshot instead of showing an empty catalogue.
const LOCAL_DATA = "./data";
const PUBLIC_DATA = "https://icysilver23.github.io/cardsignal/data";
const onPublicSite = location.hostname === "icysilver23.github.io"
  && location.pathname.startsWith("/cardsignal");
const DATA_BASES = onPublicSite ? [LOCAL_DATA] : [LOCAL_DATA, PUBLIC_DATA];
let dataBase = onPublicSite ? LOCAL_DATA : null;
let dataBasePromise = null;

function resolveDataBase() {
  if (dataBase) return Promise.resolve(dataBase);
  if (!dataBasePromise) {
    dataBasePromise = (async () => {
      for (const base of DATA_BASES) {
        try {
          const response = await fetch(`${base}/meta.json`, { cache: "no-cache" });
          if (response.ok) {
            dataBase = base;
            return base;
          }
        } catch {
          // Try the next source.
        }
      }
      dataBase = LOCAL_DATA;
      return dataBase;
    })();
  }
  return dataBasePromise;
}

const cache = {
  meta: null,
  showcase: null,
  cards: null,
  cardMap: null,
  counts: null,
  catalogue: new Map(),
  shards: new Map(),
  extras: new Map(),
  series: new Map(),
  forecast: null,
  worth: null,
  worthByCap: new Map(),
  buy: null,
  status: null,
  holdings: new Map(),
  watchlist: null,
  alerts: null,
};

const localCache = {
  holdings: null,
  watch: null,
  rules: null,
  postage: null,
};

const HOLDINGS_KEY = "cardsignal.site.holdings.v1";
const WATCH_KEY = "cardsignal.site.watch.v1";
const RULES_KEY = "cardsignal.site.alerts.v1";
const POSTAGE_KEY = "cardsignal.site.postage.v1";
const LEGACY_WATCH_KEY = "cardsignal.watch.v1";

async function getJSON(path) {
  const base = await resolveDataBase();
  const response = await fetch(`${base}/${path}`, { cache: "no-cache" });
  if (!response.ok) throw new Error(`${path} → HTTP ${response.status}`);
  return response.json();
}

function readLocal(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    return parsed ?? fallback;
  } catch {
    return fallback;
  }
}

function writeLocal(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

const todayStamp = () => new Date().toISOString();

function round2(value) {
  return Math.round(Number(value) * 100) / 100;
}

// ── shared reads ────────────────────────────────────────────────────────────

async function loadMeta() {
  if (!cache.meta) cache.meta = await getJSON("meta.json");
  return cache.meta;
}

function shardFor(cardKey) {
  const bytes = new TextEncoder().encode(cardKey);
  let h = 2166136261;
  for (const byte of bytes) {
    h ^= byte;
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h % 128;
}

async function loadShard(cardKey) {
  const shard = shardFor(cardKey);
  if (!cache.shards.has(shard)) {
    cache.shards.set(shard, getJSON(`card/${String(shard).padStart(3, "0")}.json`));
  }
  const body = await cache.shards.get(shard);
  return body;
}

async function loadExtras(cardKey) {
  if (cache.extras.has(cardKey)) return cache.extras.get(cardKey);
  const shard = await loadShard(cardKey);
  const extras = shard?.[cardKey] || null;
  if (extras) cache.extras.set(cardKey, extras);
  return extras;
}

async function loadCatalogue() {
  if (cache.cards) return cache.cards;
  const body = await getJSON("cards.json");
  const cols = body.cols;
  const rows = [];
  const map = new Map();
  for (const values of body.rows) {
    const row = {};
    for (let i = 0; i < cols.length; i += 1) row[cols[i]] = values[i];
    row._usd = Boolean(row._usd);
    rows.push(row);
    map.set(row.card_key, row);
  }
  cache.cards = rows;
  cache.cardMap = map;
  cache.counts = body.counts;
  return rows;
}

// ── live reads (real snapshot files) ────────────────────────────────────────

export async function showcase(limit = 140) {
  if (!cache.showcase) {
    const body = await getJSON("showcase.json");
    cache.showcase = body.results.filter((card) => card.image_url);
  }
  return cache.showcase;
}

export async function movers(limit = 3) {
  const body = await getJSON("movers.json");
  return { ...body, returned: Math.min(limit, (body.results || []).length), results: (body.results || []).slice(0, limit) };
}

const FILTER_IDS = new Set([
  "all", "priced", "priced_eur", "priced_eur_trend", "priced_guide", "unpriced",
  "up", "down", "under10", "under25", "under50", "under100", "over100",
]);
const ORDER_IDS = new Set(["change", "price", "eur", "guide", "newest", "name"]);
const EUR_FILTERS = new Set(["priced_eur", "priced_eur_trend"]);
const GUIDE_FILTERS = new Set(["priced_guide"]);

function shownUsdPrice(card) {
  if (card._usd) {
    if (card.observed_measure === "guide" && card.guide_value !== null && card.guide_value !== undefined) {
      return Number(card.guide_value);
    }
    return card.observed_price === null || card.observed_price === undefined ? null : Number(card.observed_price);
  }
  if (card.observed_currency === "USD" && card.observed_price !== null && card.observed_price !== undefined) {
    return Number(card.observed_price);
  }
  return null;
}

function matchesFilter(card, filter) {
  if (filter === "all") return true;
  if (filter === "priced") return card._usd;
  if (filter === "priced_eur") return !card._usd && card.observed_currency === "EUR" && card.observed_price != null;
  if (filter === "priced_eur_trend") return !card._usd && card.observed_currency === "EUR" && card.observed_measure === "trend" && card.observed_price != null;
  if (filter === "priced_guide") return !card._usd && card.observed_measure === "guide" && card.observed_currency === "USD";
  if (filter === "unpriced") return card.observed_price === null || card.observed_price === undefined;
  if (filter === "up") return card.change_90 !== null && card.change_90 !== undefined && Number(card.change_90) > 5;
  if (filter === "down") return card.change_90 !== null && card.change_90 !== undefined && Number(card.change_90) < -5;
  const price = shownUsdPrice(card);
  if (price === null) return false;
  if (filter === "under10") return price < 10;
  if (filter === "under25") return price < 25;
  if (filter === "under50") return price < 50;
  if (filter === "under100") return price < 100;
  if (filter === "over100") return price >= 100;
  return true;
}

function textCompare(a, b) {
  const left = String(a ?? "");
  const right = String(b ?? "");
  return left < right ? -1 : left > right ? 1 : 0;
}

function compareDescNullLast(a, b, field) {
  const av = a[field];
  const bv = b[field];
  const an = av === null || av === undefined;
  const bn = bv === null || bv === undefined;
  if (an && bn) return textCompare(a.card_key, b.card_key);
  if (an) return 1;
  if (bn) return -1;
  return (Number(bv) - Number(av)) || textCompare(a.card_key, b.card_key);
}

function sortCatalogue(rows, order) {
  const list = rows.slice();
  if (order === "price") {
    list.sort((a, b) => compareDescNullLast(
      { ...a, _price: a._usd ? a.observed_price : null },
      { ...b, _price: b._usd ? b.observed_price : null },
      "_price",
    ));
  } else if (order === "guide") {
    list.sort((a, b) => compareDescNullLast(a, b, "guide_value"));
  } else if (order === "eur") {
    list.sort((a, b) => compareDescNullLast(a, b, "observed_price"));
  } else if (order === "newest") {
    list.sort((a, b) => {
      const ar = a.release_date;
      const br = b.release_date;
      if ((ar == null) !== (br == null)) return ar == null ? 1 : -1;
      if (ar != null && ar !== br) return br > ar ? 1 : -1;
      return textCompare(a.set_id, b.set_id)
        || textCompare(a.local_id, b.local_id)
        || textCompare(a.card_key, b.card_key);
    });
  } else if (order === "name") {
    list.sort((a, b) => textCompare(a.name, b.name) || textCompare(a.card_key, b.card_key));
  } else {
    list.sort((a, b) => compareDescNullLast(a, b, "change_90"));
  }
  return list;
}

export async function catalogue({ offset = 0, limit = 60, filter = "all", order = "change" } = {}) {
  const rows = await loadCatalogue();
  if (!FILTER_IDS.has(filter)) filter = "all";
  if (!ORDER_IDS.has(order)) order = "change";
  if (EUR_FILTERS.has(filter) && (order === "change" || order === "price")) order = "eur";
  if (GUIDE_FILTERS.has(filter) && (order === "change" || order === "price")) order = "guide";
  const token = `${filter}|${order}`;
  if (!cache.catalogue.has(token)) {
    const filtered = rows.filter((row) => matchesFilter(row, filter));
    cache.catalogue.set(token, sortCatalogue(filtered, order));
  }
  const sorted = cache.catalogue.get(token);
  const total = cache.counts?.[filter] ?? sorted.length;
  const window = limit > 0 ? sorted.slice(offset, offset + limit) : [];
  const owned = new Set(readHoldings().map((row) => row.card_key));
  return {
    total,
    counts: cache.counts,
    offset,
    limit,
    filter,
    order,
    returned: window.length,
    results: window.map((row) => ({ ...row, owned: owned.has(row.card_key) })),
  };
}

function buildForecast(compact) {
  const report = cache.meta?.forecast_report || {};
  const common = {
    model_version: report.model_version,
    created_at: report.created_at,
    last_run: report.last_run,
    horizon_days: report.horizon_days,
    target: report.target,
    method_text: report.method_text,
    rules: report.rules,
    thresholds: report.thresholds,
    gate: report.gate,
    scope_evidence: report.scope_evidence,
    backtest: report.backtest,
    split: report.split,
    samples: report.samples,
    cards_published: report.cards_published,
    features: report.features,
    published_slices: report.published_slices,
  };
  const fc = compact || { status: "not_built", reason: "No forecast is stored.", prediction: null, eligibility: { eligible: false, missing: [] } };
  return { ...common, ...fc };
}

function currentPostageMap() {
  if (!localCache.postage) {
    localCache.postage = readLocal(POSTAGE_KEY, {}) || {};
  }
  return localCache.postage;
}

function postageState(company = "PSA") {
  const stamp = currentPostageMap()[company];
  if (stamp) {
    return {
      company,
      to_grader: {
        amount: round2(stamp.amount),
        set_on: stamp.set_on,
        source_kind: "user",
        basis: "user",
      },
    };
  }
  const fallback = cache.meta?.postage?.[company]?.to_grader?.[0]
    || cache.meta?.postage?.PSA?.to_grader?.[0]
    || null;
  if (fallback) {
    const kind = fallback.source_kind || "estimate";
    return {
      company,
      to_grader: {
        amount: round2(fallback.amount),
        set_on: fallback.verified_at || fallback.set_on || null,
        source_kind: kind,
        basis: fallback.basis || kind,
      },
    };
  }
  return { company, to_grader: null };
}

function adjustGradingForPostage(grading, postageMap) {
  if (!grading || !Array.isArray(grading.ladders)) return grading;
  const out = JSON.parse(JSON.stringify(grading));
  for (const ladder of out.ladders) {
    const stamp = postageMap[ladder.company];
    if (!stamp || !Number.isFinite(Number(stamp.amount))) continue;
    const amount = round2(stamp.amount);
    const old = ladder.ship_out === null || ladder.ship_out === undefined ? 0 : Number(ladder.ship_out);
    const delta = round2(amount - old);
    if (delta !== 0) {
      ladder.cost = round2(Number(ladder.cost || 0) + delta);
      for (const row of ladder.rows || []) {
        row.profit = round2(Number(row.profit || 0) - delta);
        row.break_even = row.profit >= 0;
      }
      const breakEven = [...(ladder.rows || [])].reverse().find((row) => row.profit >= 0 && row.basis === "sold");
      ladder.break_even_grade = breakEven ? breakEven.grade : null;
    }
    ladder.ship_out = amount;
    ladder.postage = ladder.postage || { declared_value_used: null };
    ladder.postage.to_grader = {
      amount,
      method: "your figure",
      basis: "user",
      source_url: null,
      verified_at: stamp.set_on,
      min_cards: 1,
      max_cards: null,
      max_insured_value: null,
    };
    ladder.postage_missing = (ladder.postage_missing || []).filter((item) => item !== "to_grader");
    ladder.refusals = (ladder.refusals || []).filter((line) => !String(line).startsWith(`no postage to ${ladder.company} is recorded`));
  }
  return out;
}

export async function card(key) {
  const [rows] = await Promise.all([loadCatalogue(), loadMeta()]);
  const base = cache.cardMap.get(key);
  const extras = await loadExtras(key);
  if (!base && !extras) throw new Error(`no card with key ${key}`);
  const { series: compactSeries, fc, plan: _plan, hraw: _hraw, hguide: _hguide, hnote: _hnote, hrefusal: _hrefusal, ...rest } = extras || {};
  const merged = { ...(base || { card_key: key }), ...rest };
  delete merged._usd;
  merged.gem_rate = cache.meta.gem_rates?.[merged.set_id] || null;
  merged.card_pop = cache.meta.card_pops?.[key] || null;
  merged.card_spec = cache.meta.card_specs?.[key] || null;
  merged.forecast = buildForecast(fc);
  const ownedKeys = new Set(readHoldings().map((row) => row.card_key));
  merged.owned = ownedKeys.has(key);
  merged.variants = rows
    .filter((row) => row.set_id === merged.set_id && row.local_id === merged.local_id)
    .map((row) => ({
      card_key: row.card_key,
      name: row.name,
      set_id: row.set_id,
      set_name: row.set_name,
      local_id: row.local_id,
      printed_total: row.printed_total,
      variant: row.variant,
      rarity: row.rarity,
      image_url: row.image_url,
      observed_price: row.observed_price,
      observed_currency: row.observed_currency,
      observed_date: row.observed_date,
      observed_change30: row.observed_change30,
      observed_measure: row.observed_measure,
      owned: ownedKeys.has(row.card_key),
    }));
  merged.postage = postageState("PSA");
  merged.graded = merged.graded || { count: 0, sales: [], grades: [] };
  merged.quotes = merged.quotes || [];
  merged.grading = adjustGradingForPostage(merged.grading || { ladders: [], refusals: [], assumptions: null }, currentPostageMap());
  merged.prices = [];
  if (compactSeries) cache.series.set(key, compactSeries);
  return merged;
}

function addDays(iso, days) {
  const [year, month, day] = iso.split("-").map(Number);
  const value = new Date(Date.UTC(year, month - 1, day));
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}

function expandSeries(compact, days = 0) {
  if (!compact) return null;
  const offsets = compact.o || null;
  const runs = compact.r || [];
  const points = [];
  let runIndex = 0;
  for (let i = 0; i < compact.n; i += 1) {
    while (runIndex + 1 < runs.length && runs[runIndex + 1][0] <= i) runIndex += 1;
    const dayOffset = offsets ? offsets[i] : i;
    const pointDate = addDays(compact.d0, dayOffset);
    points.push({ date: pointDate, market: runs[runIndex][1], observed: pointDate });
  }
  let kept = points;
  if (days > 0 && points.length) {
    const cutoff = addDays(points[points.length - 1].date, -(days - 1));
    kept = points.filter((point) => point.date >= cutoff);
  }
  if (!kept.length) return null;
  return {
    product_id: compact.product_id,
    source_id: compact.source_id,
    printing: compact.printing,
    currency: compact.currency,
    mapping_method: compact.mapping_method,
    mapping_confidence: compact.mapping_confidence,
    points: kept,
    first_date: kept[0].date,
    last_date: kept[kept.length - 1].date,
    last_print: compact.last_print,
    interpolated: compact.interpolated,
    primary: true,
  };
}

export async function series(key, days = 0) {
  await loadCatalogue();
  let compact = cache.series.get(key);
  if (!compact) {
    const extras = await loadExtras(key);
    compact = extras?.series || null;
    if (compact) cache.series.set(key, compact);
  }
  const base = cache.cardMap.get(key);
  const entry = expandSeries(compact, days);
  const result = {
    card_key: key,
    variant: base?.variant || "",
    days,
    series: entry ? [entry] : [],
  };
  if (!entry) result.reason = "no mapped price series for this printing";
  return result;
}

function applyPostageToWorth(body) {
  const map = currentPostageMap();
  if (!map.PSA || !Number.isFinite(Number(map.PSA.amount))) return body;
  const results = (body.results || []).map((row) => {
    if (!row.plan) return row;
    const plan = adjustPlan(row.plan, map, null);
    return {
      ...row,
      plan,
      expected_profit: plan.expected_profit ?? row.expected_profit,
      verdict: plan.verdict || row.verdict,
    };
  });
  const verdicts = { ...(body.rule?.verdicts || {}) };
  for (const rawRow of body.results || []) {
    const adjusted = results.find((row) => row.card_key === rawRow.card_key);
    if (!adjusted) continue;
    const oldVerdict = rawRow.plan?.verdict || rawRow.verdict;
    const newVerdict = adjusted.plan?.verdict || adjusted.verdict;
    if (oldVerdict && newVerdict && oldVerdict !== newVerdict) {
      if (verdicts[oldVerdict] !== undefined) verdicts[oldVerdict] = Math.max(0, verdicts[oldVerdict] - 1);
      verdicts[newVerdict] = (verdicts[newVerdict] || 0) + 1;
    }
  }
  return {
    ...body,
    postage: postageState("PSA"),
    rule: { ...(body.rule || {}), postage_missing: false, verdicts },
    results,
  };
}

export async function worthGrading(days = 30, limit = 120, maxRaw = null) {
  const cap = maxRaw === null || maxRaw === undefined || maxRaw === "" ? 0 : Number(maxRaw);
  let raw;
  if (cap > 0) {
    // Each price limit has its own snapshot file, loaded only when that filter is used.
    const file = `grading-worth-raw-${cap}.json`;
    if (!cache.worthByCap.has(file)) cache.worthByCap.set(file, await getJSON(file));
    const bucket = cache.worthByCap.get(file);
    raw = bucket[String(days)] || bucket["30"];
  } else {
    if (!cache.worth) cache.worth = await getJSON("grading-worth.json");
    raw = cache.worth[String(days)] || cache.worth["30"];
  }
  if (!raw) return null;
  const body = applyPostageToWorth(raw);
  if (limit >= 120) return body;
  return { ...body, returned: Math.min(limit, (body.results || []).length), results: (body.results || []).slice(0, limit) };
}

export async function buy(budget = 100, limit = 120) {
  if (!cache.buy) cache.buy = await getJSON("buy.json");
  const body = cache.buy[String(budget)] || cache.buy["100"];
  if (!body) return null;
  if (limit >= 120) return body;
  return { ...body, returned: Math.min(limit, (body.results || []).length), results: (body.results || []).slice(0, limit) };
}

export async function forecast() {
  if (!cache.forecast) cache.forecast = await getJSON("forecast.json");
  return cache.forecast.report;
}

export async function forecastCards(direction = "rise", limit = 60, offset = 0) {
  if (!cache.forecast) cache.forecast = await getJSON("forecast.json");
  const source = cache.forecast[direction === "sink" ? "sink" : "rise"];
  if (!source) return { status: "refused", direction, total: 0, offset, limit, results: [], reason: "No list is stored." };
  const results = offset ? [] : (source.results || []).slice(0, limit);
  return { ...source, limit, offset, returned: results.length, results };
}

// ── localStorage: My cards ──────────────────────────────────────────────────

function readHoldings() {
  if (!localCache.holdings) {
    const parsed = readLocal(HOLDINGS_KEY, []);
    localCache.holdings = Array.isArray(parsed)
      ? parsed.filter((row) => row && typeof row.card_key === "string")
      : [];
  }
  return localCache.holdings;
}

function writeHoldings(rows) {
  localCache.holdings = rows;
  writeLocal(HOLDINGS_KEY, rows);
}

function autoChance(cardKey, setRow) {
  const meta = cache.meta || {};
  const pop = meta.card_pops?.[cardKey] || null;
  const gem = meta.gem_rates?.[setRow?.set_id] || null;
  if (pop && pop.rate !== null && pop.rate !== undefined) {
    return {
      rate: Number(pop.rate),
      basis: "card",
      set_name: gem?.set_name ?? null,
      ten_count: pop.ten_count,
      graded_total: pop.graded_total,
      source: pop.source,
      source_url: pop.source_url,
      observed_on: pop.read_on,
    };
  }
  if (gem && gem.rate !== null && gem.rate !== undefined) {
    return {
      rate: Number(gem.rate),
      basis: "set",
      set_name: gem.set_name,
      ten_count: gem.ten_count,
      graded_total: gem.graded_total,
      source: gem.source,
      source_url: gem.source_url,
      observed_on: gem.observed_on,
    };
  }
  return {
    rate: null,
    basis: "assumption",
    set_name: gem?.set_name ?? null,
    ten_count: null,
    graded_total: null,
    source: null,
    source_url: null,
    observed_on: null,
  };
}

function adjustPlan(planInput, postageMap, chance) {
  const plan = JSON.parse(JSON.stringify(planInput || {}));
  const hasProfit = plan.cost !== undefined && plan.cost !== null
    && plan.net_ten !== undefined && plan.net_nine !== undefined
    && plan.raw_net !== undefined && plan.expected_profit !== undefined;

  const computeVerdict = () => {
    if (!hasProfit || plan.expected_profit === null || plan.expected_profit === undefined) return;
    const margin = Number(plan.margin ?? 10);
    plan.verdict = plan.expected_profit >= margin ? "grade" : plan.expected_profit < 0 ? "sell_raw" : "close_call";
  };

  const stamp = postageMap?.PSA;
  if (stamp && Number.isFinite(Number(stamp.amount)) && hasProfit) {
    const amount = round2(stamp.amount);
    const old = plan.ship_out === null || plan.ship_out === undefined ? 0 : Number(plan.ship_out);
    const delta = round2(amount - old);
    if (delta !== 0) {
      plan.cost = round2(Number(plan.cost) + delta);
      plan.expected_profit = round2(Number(plan.expected_profit) - delta);
    }
    plan.ship_out = amount;
    plan.postage_missing = (plan.postage_missing || []).filter((item) => item !== "to_grader");
    plan.notes = (plan.notes || []).filter((note) => !String(note).startsWith("your outbound postage is not set"));
    computeVerdict();
  }

  if (chance !== null && chance !== undefined && hasProfit) {
    const override = Math.min(1, Math.max(0, Number(chance)));
    const before = plan.chance_of_ten;
    plan.chance_of_ten = override;
    plan.expected_net = round2(override * Number(plan.net_ten) + (1 - override) * Number(plan.net_nine));
    plan.expected_profit = round2(plan.expected_net - Number(plan.cost) - Number(plan.raw_net));
    plan.notes = (plan.notes || []).filter((note) => !String(note).startsWith("no observed PSA 10 rate is stored"));
    if (before !== null && before !== undefined && override === Number(before)) {
      // same number: keep the plan's own notes and verdict untouched
    }
    computeVerdict();
  }
  return plan;
}

function planBasis(rows) {
  const kinds = new Set();
  for (const row of rows) {
    for (const source of [row.plan?.ten_source, row.plan?.nine_source]) {
      if (source?.kind) kinds.add(source.kind);
    }
  }
  if (kinds.size === 1 && kinds.has("sale")) return "sales";
  if (kinds.size === 0 || (kinds.size === 1 && kinds.has("guide"))) return "guide";
  return "mixed";
}

export async function holdings(chance = null) {
  await Promise.all([loadCatalogue(), loadMeta()]);
  const token = chance === null || chance === undefined ? "auto" : Number(chance).toFixed(2);
  if (cache.holdings.has(token)) return cache.holdings.get(token);
  const ownedRows = readHoldings()
    .slice()
    .sort((a, b) => String(b.added_at || "").localeCompare(String(a.added_at || "")) || textCompare(a.card_key, b.card_key));
  const postageMap = currentPostageMap();
  const results = [];
  for (const record of ownedRows) {
    const base = cache.cardMap.get(record.card_key);
    const extras = await loadExtras(record.card_key);
    if (!base || !extras) continue;
    const auto = autoChance(record.card_key, base);
    let rowChance;
    if (chance !== null && chance !== undefined) {
      const meta = cache.meta || {};
      const pop = meta.card_pops?.[record.card_key] || null;
      const gem = meta.gem_rates?.[base.set_id] || null;
      rowChance = {
        rate: Number(chance),
        basis: "yours",
        set_name: pop?.set_name ?? gem?.set_name ?? null,
        ten_count: gem?.ten_count ?? null,
        graded_total: gem?.graded_total ?? null,
        source: gem?.source ?? null,
        source_url: gem?.source_url ?? null,
        observed_on: gem?.observed_on ?? null,
      };
    } else {
      rowChance = auto;
    }
    const plan = adjustPlan(extras.plan, postageMap, chance === null || chance === undefined ? null : Number(chance));
    plan.chance_basis = rowChance.basis;
    results.push({
      card_key: record.card_key,
      paid_usd: record.paid_usd ?? null,
      added_at: record.added_at || null,
      name: base.name,
      set_id: base.set_id,
      set_name: base.set_name,
      local_id: base.local_id,
      variant: base.variant,
      rarity: base.rarity,
      image_url: base.image_url,
      image_url_large: base.image_url_large,
      raw: extras.hraw ?? null,
      raw_on: null,
      raw_guide: extras.hguide || null,
      raw_note: extras.hnote || null,
      raw_refusal: extras.hrefusal || null,
      chance: rowChance,
      plan,
    });
  }
  const verdicts = { grade: 0, sell_raw: 0, close_call: 0, no_data: 0 };
  for (const row of results) {
    const verdict = row.plan?.verdict;
    if (verdict && Object.prototype.hasOwnProperty.call(verdicts, verdict)) verdicts[verdict] += 1;
  }
  const rates = results.map((row) => row.chance.rate).filter((rate) => rate !== null && rate !== undefined);
  const body = {
    total: results.length,
    chance_of_ten: chance === null || chance === undefined ? null : Number(chance),
    chance: {
      card_rows: results.filter((row) => row.chance.basis === "card").length,
      observed_rows: results.filter((row) => row.chance.basis === "set").length,
      assumed_rows: results.filter((row) => row.chance.basis === "assumption").length,
      min_rate: rates.length ? Math.min(...rates) : null,
      max_rate: rates.length ? Math.max(...rates) : null,
    },
    totals: {
      raw: round2(results.reduce((sum, row) => sum + (row.raw == null ? 0 : Number(row.raw)), 0)),
      expected_profit: round2(results.reduce((sum, row) => sum + (row.plan?.expected_profit == null ? 0 : Number(row.plan.expected_profit)), 0)),
      ...verdicts,
    },
    basis: planBasis(results),
    note: "Each plan compares grading at PSA with selling the card raw today. A card with stored slab sales uses the median sold price for grade 9 and 10 and shows the PriceCharting guide beside it; a card without sales uses the guide value. The chance of a 10 is the share of the card's set that PSA graded a 10, which describes the cards people sent in, not the odds for one copy.",
    assumptions: cache.meta?.assumptions || { sell_fee_pct: 0.1325, sell_fee_fixed: 0.3, ship_raw: 5, ship_graded: 8, supplies: 1.5 },
    postage: postageState("PSA"),
    results,
  };
  cache.holdings.set(token, body);
  return body;
}

export async function setOwned(cardKey, owned) {
  await loadCatalogue();
  if (owned && !cache.cardMap.has(cardKey)) throw new Error(`no card with key ${cardKey}`);
  const rows = readHoldings().slice();
  const index = rows.findIndex((row) => row.card_key === cardKey);
  if (owned && index < 0) rows.unshift({ card_key: cardKey, added_at: todayStamp() });
  if (!owned && index >= 0) rows.splice(index, 1);
  writeHoldings(rows);
  cache.holdings.clear();
  return { card_key: cardKey, owned: Boolean(owned), total: rows.length };
}

export async function restoreHoldings(payload) {
  await loadCatalogue();
  const incoming = Array.isArray(payload?.holdings) ? payload.holdings : null;
  if (!incoming) throw new Error("That file is not a CardSignal collection backup.");
  const rows = readHoldings().slice();
  const present = new Set(rows.map((row) => row.card_key));
  let restored = 0;
  let missing = 0;
  let already = 0;
  for (const item of incoming) {
    const key = item?.card_key;
    if (!key || typeof key !== "string") continue;
    if (!cache.cardMap.has(key)) { missing += 1; continue; }
    if (present.has(key)) { already += 1; continue; }
    const record = { card_key: key, added_at: item.added_at || todayStamp() };
    if (item.paid_usd !== null && item.paid_usd !== undefined && Number.isFinite(Number(item.paid_usd))) {
      record.paid_usd = Number(item.paid_usd);
    }
    rows.unshift(record);
    present.add(key);
    restored += 1;
  }
  writeHoldings(rows);
  cache.holdings.clear();
  return { restored, already_owned: already, missing_catalogue: missing, total: rows.length };
}

export function backupPayload() {
  const holdings = readHoldings().map((row) => ({ ...row }));
  return {
    version: 1,
    saved_at: todayStamp(),
    count: holdings.length,
    holdings,
  };
}

export async function setPostage(company, toGrader) {
  const name = String(company || "PSA").trim().toUpperCase() || "PSA";
  const amount = Number(toGrader);
  if (!Number.isFinite(amount) || amount < 0) {
    throw new Error("the postage must be a real amount of zero or more");
  }
  const map = { ...currentPostageMap() };
  map[name] = { amount: round2(amount), set_on: new Date().toISOString().slice(0, 10), source_kind: "user" };
  localCache.postage = map;
  writeLocal(POSTAGE_KEY, map);
  cache.holdings.clear();
  cache.extras.clear();
  cache.shards.clear();
  return postageState(name);
}

// ── localStorage: watchlist and alerts ──────────────────────────────────────

const RULE_KINDS = ["price_above", "price_below", "move_30_up", "move_30_down", "move_90_up", "move_90_down", "direction_change"];
const KIND_LABELS = {
  price_above: "Price at or above",
  price_below: "Price at or below",
  move_30_up: "30-print rise of at least",
  move_30_down: "30-print fall of at least",
  move_90_up: "90-print rise of at least",
  move_90_down: "90-print fall of at least",
  direction_change: "Predicted direction changes",
};
const DIRECTION_LABELS = { rise: "Predicted to rise", sink: "Predicted to sink", none: "No clear direction" };
const DIRECTION_WORDS = { rise: "rise", sink: "sink", none: "no clear direction" };
const WATCH_NOTE = "Alerts are checked against the newest stored price signal and forecast for each watched card. A missing price, change or predicted direction leaves the rule unchecked and says why.";

function readWatch() {
  if (!localCache.watch) {
    const parsed = readLocal(WATCH_KEY, []);
    localCache.watch = Array.isArray(parsed)
      ? parsed.filter((row) => row && typeof row.card_key === "string")
      : [];
  }
  return localCache.watch;
}

function writeWatch(rows) {
  localCache.watch = rows;
  writeLocal(WATCH_KEY, rows);
}

function readRules() {
  if (!localCache.rules) {
    const parsed = readLocal(RULES_KEY, []);
    localCache.rules = Array.isArray(parsed)
      ? parsed.filter((row) => row && typeof row.card_key === "string" && RULE_KINDS.includes(row.kind))
      : [];
  }
  return localCache.rules;
}

function writeRules(rows) {
  localCache.rules = rows;
  writeLocal(RULES_KEY, rows);
}

async function migrateLegacyWatch() {
  const legacy = readLocal(LEGACY_WATCH_KEY, []);
  if (!Array.isArray(legacy) || !legacy.length) return;
  await loadCatalogue();
  const rows = readWatch().slice();
  const present = new Set(rows.map((row) => row.card_key));
  for (const entry of legacy) {
    const key = entry?.card_key || (typeof entry === "string" ? entry : null);
    if (!key || present.has(key) || !cache.cardMap.has(key)) continue;
    rows.unshift({ card_key: key, added_at: entry?.added_at || todayStamp() });
    present.add(key);
  }
  writeWatch(rows);
  try { localStorage.removeItem(LEGACY_WATCH_KEY); } catch { /* private mode */ }
}

function forecastView(card, extras) {
  const state = buildForecast(extras?.fc);
  const prediction = state.prediction;
  if (prediction) {
    const direction = prediction.direction;
    const previous = prediction.previous_direction;
    return {
      status: state.status,
      direction,
      direction_label: DIRECTION_LABELS[String(direction)] || null,
      probability_rise: prediction.probability_rise,
      probability_sink: prediction.probability_sink ?? (prediction.probability_rise != null ? 1 - Number(prediction.probability_rise) : null),
      asof: prediction.asof,
      computed_at: prediction.computed_at,
      previous_direction: previous,
      previous_direction_label: previous ? DIRECTION_LABELS[String(previous)] || null : null,
      previous_computed_at: prediction.previous_computed_at,
      reason: state.reason,
    };
  }
  return {
    status: state.status,
    direction: null,
    direction_label: null,
    probability_rise: null,
    probability_sink: null,
    asof: null,
    computed_at: null,
    previous_direction: null,
    previous_direction_label: null,
    previous_computed_at: null,
    reason: state.reason,
  };
}

function ruleBase(rule, card) {
  const kind = String(rule.kind);
  const label = KIND_LABELS[kind] || kind;
  let threshold = null;
  let thresholdText = null;
  let conditionText = label;
  if (kind !== "direction_change") {
    threshold = Number(rule.threshold);
    thresholdText = kind.startsWith("price_") ? `$${threshold.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : `${Number(threshold.toFixed(2))}%`;
    conditionText = `${label} ${thresholdText}`;
  }
  return {
    rule_id: Number(rule.rule_id),
    card_key: rule.card_key,
    kind,
    kind_label: label,
    threshold,
    threshold_text: thresholdText,
    condition_text: conditionText,
    created_at: rule.created_at || null,
    name: card?.name,
    local_id: card?.local_id,
    set_name: card?.set_name,
    set_id: card?.set_id,
    image_url: card?.image_url,
  };
}

function uncheckable(rule, card, reason) {
  const base = ruleBase(rule, card);
  return {
    ...base,
    triggered: false,
    value: null,
    value_text: null,
    observed_on: card?._watch_asof ?? null,
    reason,
    summary: `${base.condition_text} — not checked: ${reason}`,
  };
}

function evaluateRule(rule, card, watchForecast) {
  const kind = String(rule.kind);
  const base = ruleBase(rule, card);
  const source = card?._watch_source || {};
  if (kind === "direction_change") {
    const current = watchForecast?.direction;
    const previous = watchForecast?.previous_direction;
    if (!current) return uncheckable(rule, card, "no current predicted direction is stored for this card");
    if (!previous) {
      return uncheckable(rule, card, `no earlier predicted direction is stored for this card (current ${DIRECTION_WORDS[current] || current})`);
    }
    const triggered = current !== previous;
    const when = watchForecast?.asof || source.asof || "date not stored";
    const summary = triggered
      ? `Predicted direction changed from ${DIRECTION_WORDS[previous] || previous} to ${DIRECTION_WORDS[current] || current} (forecast data ${when}).`
      : `Predicted direction is still ${DIRECTION_WORDS[current] || current} (forecast data ${when}).`;
    return {
      ...base,
      triggered,
      value: current,
      value_text: DIRECTION_LABELS[current] || current,
      observed_on: watchForecast?.asof || null,
      reason: null,
      summary,
      current_direction: current,
      previous_direction: previous,
    };
  }
  const threshold = Number(rule.threshold);
  const moneyText = (value) => `$${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const pctText = (value) => `${value >= 0 ? "+" : ""}${Number(value).toFixed(1)}%`;
  if (kind.startsWith("price_")) {
    const price = source.price === null || source.price === undefined ? null : Number(source.price);
    if (price === null || !Number.isFinite(price) || price <= 0) {
      return uncheckable(rule, card, "no USD marketplace price is stored for this card");
    }
    const triggered = kind === "price_above" ? price >= threshold : price <= threshold;
    const direction = kind === "price_above" ? "at or above" : "at or below";
    const summary = `Price is ${moneyText(price)}, ${direction} your ${moneyText(threshold)} level (observed ${source.asof || "date not stored"}).`;
    return { ...base, triggered, value: price, value_text: moneyText(price), observed_on: source.asof || null, reason: null, summary };
  }
  const window = kind.startsWith("move_30") ? "30" : "90";
  const raw = window === "30" ? source.change_30 : source.change_90;
  const value = raw === null || raw === undefined ? null : Number(raw);
  if (value === null || !Number.isFinite(value)) {
    return uncheckable(rule, card, `no ${window}-print change is stored for this card`);
  }
  const up = kind.endsWith("_up");
  const triggered = up ? value >= threshold : value <= -threshold;
  const direction = up ? "rise" : "fall";
  const summary = `${window}-print change is ${pctText(value)}, meeting your ${direction} of at least ${Number(threshold)}% (observed ${source.asof || "date not stored"}).`;
  return { ...base, triggered, value, value_text: pctText(value), observed_on: source.asof || null, reason: null, summary };
}

async function buildWatchlistData() {
  await Promise.all([loadCatalogue(), loadMeta()]);
  const watched = readWatch().slice().sort((a, b) => String(b.added_at || "").localeCompare(String(a.added_at || "")) || textCompare(a.card_key, b.card_key));
  const rules = readRules().slice().sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")) || Number(a.rule_id) - Number(b.rule_id));
  const cards = [];
  let triggered = 0;
  for (const record of watched) {
    const base = cache.cardMap.get(record.card_key);
    if (!base) continue;
    const extras = await loadExtras(record.card_key);
    const watchForecast = forecastView(base, extras);
    const usd = base._usd;
    const price = usd && base.observed_price != null ? Number(base.observed_price) : null;
    const asof = usd ? base.observed_date || null : null;
    const change30 = usd && base.observed_change30 != null ? Number(base.observed_change30) : null;
    const change90 = usd && base.change_90 != null ? Number(base.change_90) : null;
    const card = {
      card_key: base.card_key,
      added_at: record.added_at || null,
      name: base.name,
      set_id: base.set_id,
      set_name: base.set_name,
      local_id: base.local_id,
      variant: base.variant,
      image_url: base.image_url,
      image_url_large: base.image_url_large,
      price,
      asof,
      change_30: change30,
      change_90: change90,
      forecast: watchForecast,
      alerts: [],
    };
    const enriched = {
      ...base,
      _watch_source: { price, asof, change_30: change30, change_90: change90 },
      _watch_asof: asof,
    };
    for (const rule of rules.filter((item) => item.card_key === record.card_key)) {
      const evaluated = evaluateRule(rule, enriched, watchForecast);
      if (evaluated.triggered) triggered += 1;
      card.alerts.push(evaluated);
    }
    cards.push(card);
  }
  return {
    total: cards.length,
    total_rules: rules.length,
    triggered,
    results: cards,
    note: WATCH_NOTE,
  };
}

export async function loadWatchlist(force = false) {
  if (!force && cache.watchlist) return cache.watchlist;
  await migrateLegacyWatch();
  cache.watchlist = await buildWatchlistData();
  return cache.watchlist;
}

export function watchlist() {
  return cache.watchlist?.results || [];
}

export function isWatched(key) {
  return readWatch().some((card) => card.card_key === key);
}

export async function setWatched(cardKey, watched) {
  await loadCatalogue();
  if (watched && !cache.cardMap.has(cardKey)) throw new Error(`no card with key ${cardKey}`);
  const rows = readWatch().slice();
  const existing = rows.findIndex((row) => row.card_key === cardKey);
  let rulesRemoved = 0;
  if (watched && existing < 0) rows.unshift({ card_key: cardKey, added_at: todayStamp() });
  if (!watched && existing >= 0) {
    rows.splice(existing, 1);
    const remaining = readRules().filter((rule) => rule.card_key !== cardKey);
    rulesRemoved = readRules().length - remaining.length;
    writeRules(remaining);
  }
  writeWatch(rows);
  cache.watchlist = null;
  cache.alerts = null;
  await loadWatchlist(true);
  return { card_key: cardKey, watched: Boolean(watched), total: rows.length, rules_removed: rulesRemoved };
}

export async function addAlert(cardKey, kind, threshold) {
  await loadCatalogue();
  if (!cache.cardMap.has(cardKey)) throw new Error(`no card with key ${cardKey}`);
  const normalized = String(kind || "").trim().toLowerCase();
  if (!RULE_KINDS.includes(normalized)) throw new Error(`unknown alert kind ${kind}`);
  let amount = null;
  if (normalized !== "direction_change") {
    if (threshold === null || threshold === undefined) throw new Error("this alert kind needs a threshold above zero");
    amount = Number(threshold);
    if (!Number.isFinite(amount) || amount <= 0) throw new Error("the alert threshold must be a real number above zero");
  }
  const watchRows = readWatch().slice();
  if (!watchRows.some((row) => row.card_key === cardKey)) {
    watchRows.unshift({ card_key: cardKey, added_at: todayStamp() });
    writeWatch(watchRows);
  }
  const rules = readRules().slice();
  let existing = rules.find((rule) => rule.card_key === cardKey && rule.kind === normalized
    && ((amount === null && rule.threshold === null) || Number(rule.threshold) === amount));
  if (!existing) {
    const nextId = rules.reduce((max, rule) => Math.max(max, Number(rule.rule_id) || 0), 0) + 1;
    existing = { rule_id: nextId, card_key: cardKey, kind: normalized, threshold: amount, created_at: todayStamp() };
    rules.push(existing);
    writeRules(rules);
  }
  cache.watchlist = null;
  cache.alerts = null;
  await loadWatchlist(true);
  const card = watchlist().find((item) => item.card_key === cardKey);
  return card?.alerts.find((rule) => Number(rule.rule_id) === Number(existing.rule_id)) || existing;
}

export async function removeAlert(ruleId) {
  const rules = readRules().slice();
  const remaining = rules.filter((rule) => Number(rule.rule_id) !== Number(ruleId));
  const deleted = remaining.length !== rules.length;
  writeRules(remaining);
  cache.watchlist = null;
  cache.alerts = null;
  return { rule_id: Number(ruleId), deleted, total_rules: remaining.length };
}

export async function loadAlerts(force = false) {
  if (!force && cache.alerts) return cache.alerts;
  const state = await loadWatchlist(true);
  const active = [];
  for (const card of state.results) {
    for (const rule of card.alerts) if (rule.triggered) active.push(rule);
  }
  cache.alerts = {
    total_rules: state.total_rules,
    triggered: active.length,
    evaluated_at: todayStamp(),
    results: active,
    note: state.note,
  };
  return cache.alerts;
}

export function alertsData() {
  return cache.alerts;
}

const foldSearch = (value) => String(value ?? "")
  .normalize("NFD")
  .replace(/[\u0300-\u036f]/g, "")
  .toLowerCase();

function numberForms(row) {
  const local = foldSearch(row.local_id);
  const total = row.printed_total;
  if (!local || total === null || total === undefined || total === "") return [];
  const plainLocal = local.replace(/^0+(?=\d)/, "");
  return [...new Set([`${local}/${total}`, `${plainLocal}/${total}`])];
}

function searchText(row) {
  return foldSearch([
    row.name,
    row.set_name,
    row.set_id,
    row.local_id,
    row.printed_total,
    ...numberForms(row),
    row.card_key,
    row.variant,
    row.rarity,
    row.illustrator,
    row.subtypes,
  ].filter(Boolean).join(" "));
}

export async function search(query, limit = 8) {
  const text = String(query || "").trim();
  if (!text) return { query: text, total: 0, offset: 0, returned: 0, results: [] };
  const rows = await loadCatalogue();
  const owned = new Set(readHoldings().map((row) => row.card_key));
  const normalise = (token) => token
    .replace(/^#/, "")
    .replace(/^(\d+)\/(\d+)$/, (_, left, right) => `${Number(left)}/${Number(right)}`);
  const tokens = foldSearch(text)
    .replace(/\s*\/\s*/g, "/")
    .split(/\s+/)
    .filter(Boolean)
    .map(normalise);
  if (!tokens.length) return { query: text, total: 0, offset: 0, returned: 0, results: [] };
  const phrase = tokens.join(" ");
  // A query can name a card, a set, a set code or a card number (for example DP10
  // or 85/124). Every word must match somewhere across those fields, so
  // "DP10 Infernape" and "black star promo infernape" both find the same promo card.
  const matches = rows.filter((row) => {
    const value = searchText(row);
    return tokens.every((token) => value.includes(token));
  });
  const score = (row) => {
    const name = foldSearch(row.name);
    const local = foldSearch(row.local_id);
    const setId = foldSearch(row.set_id);
    const setName = foldSearch(row.set_name);
    if (name === phrase || local === phrase || setId === phrase) return 0;
    if (numberForms(row).includes(phrase)) return 0;
    if (name.startsWith(phrase)) return 1;
    if (local.startsWith(phrase) || setId.startsWith(phrase)) return 2;
    if (setName.startsWith(phrase)) return 3;
    if (name.includes(phrase)) return 4;
    return 5;
  };
  matches.sort((a, b) =>
    (score(a) - score(b))
      || (String(a.name || "").length - String(b.name || "").length)
      || textCompare(a.name, b.name)
      || textCompare(a.set_id, b.set_id)
      || textCompare(a.local_id, b.local_id)
      || textCompare(a.variant, b.variant));
  const results = matches.slice(0, limit).map((row) => ({
    card_key: row.card_key,
    name: row.name,
    set_id: row.set_id,
    set_name: row.set_name,
    local_id: row.local_id,
    printed_total: row.printed_total,
    variant: row.variant,
    rarity: row.rarity,
    illustrator: row.illustrator,
    image_url: row.image_url,
    image_url_large: row.image_url_large,
    observed_price: row.observed_price,
    observed_currency: row.observed_currency,
    observed_date: row.observed_date,
    observed_change30: row.observed_change30,
    observed_measure: row.observed_measure,
    owned: owned.has(row.card_key),
  }));
  return { query: text, total: matches.length, offset: 0, returned: results.length, results };
}

export async function loadStatus() {
  if (!cache.status) {
    const meta = await loadMeta();
    cache.status = meta.status;
  }
  return cache.status;
}

// ── formatting ──────────────────────────────────────────────────────────────

export const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

const missing = (value) => value === null || value === undefined || !Number.isFinite(Number(value));

const CURRENCY_SYMBOL = { USD: "$", EUR: "€" };

// A missing number renders as an em dash. Never as $0.00, which reads as a price.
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
  const observed = Number(card?.observed_price);
  const priced = Number.isFinite(observed) && observed > 0;
  const key = `${card?.card_key || "unknown"}|${priced ? observed : ""}`;
  if (metricsByKey.has(key)) return metricsByKey.get(key);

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
    measure: card?.observed_measure || null,
    observedDate: card?.observed_date || null,
    change30: Number.isFinite(change30) ? change30 : null,
    change90: Number.isFinite(change90) ? change90 : null,
    prints90: card?.prints_90 === null || card?.prints_90 === undefined ? null : Number(card.prints_90),
  };

  metricsByKey.set(key, value);
  return value;
}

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

export function primarySeries(payload, productId = null) {
  const entries = (payload?.series || [])
    .map((entry) => ({
      ...entry,
      points: (entry.points || []).filter((point) => point.market !== null && point.market !== undefined),
    }))
    .filter((entry) => entry.points.length > 0);
  if (!entries.length) return null;
  if (productId) {
    const headline = entries.find((entry) => entry.product_id === productId);
    if (headline) return headline;
  }
  return entries.find((entry) => entry.primary) || entries.sort((a, b) => b.points.length - a.points.length)[0];
}

export function changeOver(values, prints) {
  if (!values || values.length < 2 || prints < 1) return null;
  const start = values[values.length - 1 - prints];
  const end = values[values.length - 1];
  if (!Number.isFinite(start) || !Number.isFinite(end) || start === 0) return null;
  return Math.round(((end - start) / start) * 1000) / 10;
}
