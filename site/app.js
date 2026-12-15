/* CardSignal public demo — interactive static showcase.
   All data comes from site/data.js and is sample data only. Lists are stored in
   this browser's localStorage. Nothing is sent to a server. */
(() => {
  "use strict";

  const DATA = window.CARDSIGNAL_DEMO;
  const el = (id) => document.getElementById(id);

  if (!DATA || !Array.isArray(DATA.cards) || !el("catalogue-grid")) {
    const grid = el("catalogue-grid");
    if (grid) grid.innerHTML = '<p class="empty-state">Sample data could not load.</p>';
    return;
  }

  const WATCH_KEY = "cardsignal.demo.watchlist";
  const OWN_KEY = "cardsignal.demo.owned";
  const ELEMENT_STYLES = {
    Fire: { a: "#f08a4b", b: "#5e1c22", soft: "rgba(255, 193, 120, 0.55)" },
    Water: { a: "#3f7fe0", b: "#14264d", soft: "rgba(135, 199, 255, 0.5)" },
    Grass: { a: "#3f9b68", b: "#12302b", soft: "rgba(155, 235, 170, 0.45)" },
    Psychic: { a: "#9a63e8", b: "#321b5e", soft: "rgba(207, 171, 255, 0.5)" },
    Lightning: { a: "#d9aa32", b: "#5c3b0d", soft: "rgba(255, 231, 143, 0.55)" },
    Darkness: { a: "#54506e", b: "#14131f", soft: "rgba(161, 153, 206, 0.42)" },
    Metal: { a: "#7d8b9d", b: "#27313f", soft: "rgba(214, 229, 244, 0.5)" },
    Dragon: { a: "#b7793a", b: "#3b2713", soft: "rgba(255, 207, 142, 0.45)" }
  };

  const moneyFmt = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  const pctFmt = new Intl.NumberFormat("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const money = (value) => (Number.isFinite(value) ? moneyFmt.format(value) : "—");
  const pct = (value) => (Number.isFinite(value) ? `${value > 0 ? "+" : ""}${pctFmt.format(value)}%` : "—");
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
  const cls = (value) => (value > 0 ? "pos" : value < 0 ? "neg" : "muted");

  const cards = DATA.cards.map((raw) => {
    const history = raw.history.map(Number);
    const price = history[history.length - 1];
    const change30 = (price / history[8] - 1) * 100;
    const change90 = (price / history[0] - 1) * 100;
    const low = Math.min(...history);
    const high = Math.max(...history);
    const rangePos = high > low ? ((price - low) / (high - low)) * 100 : 0;
    return { ...raw, history, price, change30, change90, low, high, rangePos };
  });
  const cardMap = new Map(cards.map((card) => [card.id, card]));

  function loadIds(key) {
    try {
      const raw = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(raw) ? [...new Set(raw.filter((id) => cardMap.has(id)))] : [];
    } catch {
      return [];
    }
  }

  function saveIds(key, ids) {
    try {
      localStorage.setItem(key, JSON.stringify(ids));
    } catch {
      showToast("This browser blocked local storage, so this change will not persist.");
    }
  }

  const state = {
    watch: loadIds(WATCH_KEY),
    owned: loadIds(OWN_KEY),
    filter: "all",
    query: "",
    sort: "move-desc"
  };

  let toastTimer = 0;
  function showToast(message) {
    const toast = el("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("is-on");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toast.classList.remove("is-on"), 2400);
  }

  function art(card) {
    const style = ELEMENT_STYLES[card.element] || ELEMENT_STYLES.Fire;
    const initials = card.name.replace(/\s+ex$/i, "").slice(0, 2).toUpperCase();
    return `<div class="card-art" aria-hidden="true" style="--art-a:${style.a};--art-b:${style.b};--art-soft:${style.soft}">
      <span class="art-top"><span>${esc(card.element)}</span><span>${esc(card.number)}</span></span>
      <span class="art-core"><span class="art-monogram">${esc(initials)}</span></span>
      <span class="art-bottom"><span>${esc(card.name)}</span><span>Sample</span></span>
      <span class="art-gloss"></span>
    </div>`;
  }

  function watchBtn(card, on, withLabel = false) {
    const label = `${on ? "Remove" : "Add"} ${card.name} ${on ? "from" : "to"} sample watchlist`;
    return `<button class="mini-btn watch-btn ${withLabel ? "with-label" : ""} ${on ? "is-on" : ""}" type="button"
      data-watch="${esc(card.id)}" aria-pressed="${on}" aria-label="${esc(label)}"
      title="${on ? "Remove from watchlist" : "Add to watchlist"}">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20s-7.2-4.4-7.2-9.4A4.1 4.1 0 0 1 12 7.5a4.1 4.1 0 0 1 7.2 3.1C19.2 15.6 12 20 12 20Z" fill="${on ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>
      ${withLabel ? `<span data-watch-text>${on ? "Watching" : "Watchlist"}</span>` : ""}
    </button>`;
  }

  function ownBtn(card, on, withLabel = false) {
    const label = `${on ? "Remove" : "Mark"} ${card.name} ${on ? "from" : "in"} sample My cards`;
    const text = withLabel ? (on ? "Owned" : "+ Add to My cards") : (on ? "Owned" : "+ Own");
    return `<button class="mini-btn own-btn ${withLabel ? "with-label" : ""} ${on ? "is-on" : ""}" type="button"
      data-own="${esc(card.id)}" aria-pressed="${on}" aria-label="${esc(label)}"
      title="${on ? "Remove from My cards" : "Add to My cards"}">${withLabel ? `<span data-own-text>${text}</span>` : text}</button>`;
  }

  function renderHero() {
    const host = el("hero-art");
    if (!host) return;
    const picks = [cards[0], cards[10], cards[5]].filter(Boolean);
    host.innerHTML = picks.map((card, index) => `<div class="hero-card hero-card--${index + 1}">${art(card)}</div>`).join("");
  }

  function tile(card) {
    const watched = state.watch.includes(card.id);
    const owned = state.owned.includes(card.id);
    return `<article class="card-tile" data-card="${esc(card.id)}">
      <button class="card-open" type="button" data-open-card="${esc(card.id)}" aria-label="Open sample detail for ${esc(card.name)}">
        ${art(card)}
        <span class="tile-body">
          <span class="tile-meta">${esc(card.set)} · ${esc(card.number)}</span>
          <span class="tile-name">${esc(card.name)}</span>
          <span class="tile-row">
            <span class="tile-price">${money(card.price)}</span>
            <span class="change ${cls(card.change90)}">${pct(card.change90)} <small>90d</small></span>
          </span>
        </span>
      </button>
      <div class="tile-actions">
        ${watchBtn(card, watched)}
        ${ownBtn(card, owned)}
      </div>
    </article>`;
  }

  function filteredCards() {
    const query = state.query.trim().toLowerCase();
    const list = cards.filter((card) => {
      if (state.filter === "up" && !(card.change90 > 0)) return false;
      if (state.filter === "down" && !(card.change90 < 0)) return false;
      if (state.filter === "under25" && !(card.price < 25)) return false;
      if (!query) return true;
      return [card.name, card.set, card.number, card.element, card.rarity].join(" ").toLowerCase().includes(query);
    });
    const sorters = {
      "move-desc": (a, b) => b.change90 - a.change90,
      "price-desc": (a, b) => b.price - a.price,
      "price-asc": (a, b) => a.price - b.price,
      "name": (a, b) => a.name.localeCompare(b.name)
    };
    return list.sort(sorters[state.sort] || sorters["move-desc"]);
  }

  function renderCatalogue() {
    const grid = el("catalogue-grid");
    const list = filteredCards();
    grid.innerHTML = list.length
      ? list.map(tile).join("")
      : '<p class="empty-state">No sample cards match these filters. Try “All” or clear the search.</p>';
    el("catalogue-count").textContent = `Showing ${list.length} of ${cards.length} sample cards`;
    document.querySelectorAll(".filter-chip").forEach((btn) => {
      const on = btn.dataset.filter === state.filter;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
  }

  function savedRow(card, kind) {
    const removeLabel = kind === "watch" ? "sample watchlist" : "sample My cards";
    const attr = kind === "watch" ? "data-watch" : "data-own";
    return `<div class="saved-row">
      <button class="saved-thumb" type="button" tabindex="-1" data-open-card="${esc(card.id)}" aria-label="Open ${esc(card.name)}">${art(card)}</button>
      <span class="saved-info">
        <button class="saved-name" type="button" data-open-card="${esc(card.id)}">${esc(card.name)}</button>
        <span class="saved-meta">${esc(card.set)} · ${money(card.price)} sample</span>
      </span>
      <span class="change ${cls(card.change90)}">${pct(card.change90)}</span>
      <button class="row-btn" type="button" ${attr}="${esc(card.id)}" aria-label="Remove ${esc(card.name)} from ${removeLabel}">Remove</button>
    </div>`;
  }

  function renderDesk() {
    const watched = state.watch.map((id) => cardMap.get(id)).filter(Boolean);
    const owned = state.owned.map((id) => cardMap.get(id)).filter(Boolean);
    el("watch-count").textContent = `${watched.length} ${watched.length === 1 ? "card" : "cards"}`;
    el("owned-count").textContent = `${owned.length} ${owned.length === 1 ? "card" : "cards"}`;
    el("watch-list").innerHTML = watched.length
      ? watched.map((card) => savedRow(card, "watch")).join("")
      : '<p class="empty">No cards watched yet. Press the heart on any sample card to add it.</p>';
    el("owned-list").innerHTML = owned.length
      ? owned.map((card) => savedRow(card, "owned")).join("")
      : '<p class="empty">No cards in My cards yet. Press <strong>+ Own</strong> on any sample card to add it.</p>';
    if (owned.length) {
      const total = owned.reduce((sum, card) => sum + card.price, 0);
      el("owned-total").textContent = `Total sample price: ${money(total)}. This adds up sample prices only and is not a real valuation.`;
    } else {
      el("owned-total").textContent = "Cards you mark as owned appear here.";
    }
  }

  function syncToggles() {
    cards.forEach((card) => {
      const watched = state.watch.includes(card.id);
      const owned = state.owned.includes(card.id);
      document.querySelectorAll(`.mini-btn[data-watch="${card.id}"]`).forEach((btn) => {
        btn.classList.toggle("is-on", watched);
        btn.setAttribute("aria-pressed", String(watched));
        btn.setAttribute("aria-label", `${watched ? "Remove" : "Add"} ${card.name} ${watched ? "from" : "to"} sample watchlist`);
        btn.title = watched ? "Remove from watchlist" : "Add to watchlist";
        const path = btn.querySelector("path");
        if (path) path.setAttribute("fill", watched ? "currentColor" : "none");
        const label = btn.querySelector("[data-watch-text]");
        if (label) label.textContent = watched ? "Watching" : "Watchlist";
      });
      document.querySelectorAll(`.mini-btn[data-own="${card.id}"]`).forEach((btn) => {
        btn.classList.toggle("is-on", owned);
        btn.setAttribute("aria-pressed", String(owned));
        btn.setAttribute("aria-label", `${owned ? "Remove" : "Mark"} ${card.name} ${owned ? "from" : "in"} sample My cards`);
        btn.title = owned ? "Remove from My cards" : "Add to My cards";
        const label = btn.querySelector("[data-own-text]");
        if (label) label.textContent = owned ? "Owned" : "+ Add to My cards";
        else btn.textContent = owned ? "Owned" : "+ Own";
      });
    });
  }

  function toggleWatch(id) {
    const card = cardMap.get(id);
    if (!card) return;
    const on = state.watch.includes(id);
    state.watch = on ? state.watch.filter((entry) => entry !== id) : [id, ...state.watch];
    saveIds(WATCH_KEY, state.watch);
    syncToggles();
    renderDesk();
    showToast(on ? `Removed ${card.name} from your sample watchlist.` : `Added ${card.name} to your sample watchlist.`);
  }

  function toggleOwn(id) {
    const card = cardMap.get(id);
    if (!card) return;
    const on = state.owned.includes(id);
    state.owned = on ? state.owned.filter((entry) => entry !== id) : [id, ...state.owned];
    saveIds(OWN_KEY, state.owned);
    syncToggles();
    renderDesk();
    showToast(on ? `Removed ${card.name} from sample My cards.` : `Added ${card.name} to sample My cards.`);
  }

  function chartSvg(card) {
    const width = 640;
    const height = 190;
    const padX = 14;
    const padY = 18;
    const min = card.low;
    const max = card.high;
    const span = max - min || 1;
    const points = card.history.map((value, index) => ({
      x: padX + (index / (card.history.length - 1)) * (width - padX * 2),
      y: padY + (1 - (value - min) / span) * (height - padY * 2)
    }));
    let line = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
    for (let i = 0; i < points.length - 1; i += 1) {
      const from = points[i];
      const to = points[i + 1];
      const mid = ((from.x + to.x) / 2).toFixed(1);
      line += ` C ${mid} ${from.y.toFixed(1)}, ${mid} ${to.y.toFixed(1)}, ${to.x.toFixed(1)} ${to.y.toFixed(1)}`;
    }
    const last = points[points.length - 1];
    const area = `${line} L ${last.x.toFixed(1)} ${height} L ${points[0].x.toFixed(1)} ${height} Z`;
    const grid = [0.25, 0.5, 0.75].map((fraction) => {
      const y = (padY + fraction * (height - padY * 2)).toFixed(1);
      return `<line x1="${padX}" y1="${y}" x2="${width - padX}" y2="${y}" class="chart-grid-line"/>`;
    }).join("");
    return `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="Sample 90-day price line for ${esc(card.name)}">
      <defs>
        <linearGradient id="chart-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#a6b9ff" stop-opacity="0.28"/>
          <stop offset="100%" stop-color="#a6b9ff" stop-opacity="0"/>
        </linearGradient>
      </defs>
      ${grid}
      <path d="${area}" fill="url(#chart-fill)"/>
      <path d="${line}" fill="none" stroke="#a6b9ff" stroke-width="2.2" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
      <circle cx="${last.x.toFixed(1)}" cy="${last.y.toFixed(1)}" r="4" fill="#a6b9ff" stroke="#111114" stroke-width="2" vector-effect="non-scaling-stroke"/>
    </svg>`;
  }

  const dialog = el("card-dialog");
  const dialogBody = el("dialog-body");

  function openCard(id) {
    const card = cardMap.get(id);
    if (!card || !dialog || !dialogBody) return;
    const watched = state.watch.includes(card.id);
    const owned = state.owned.includes(card.id);
    dialogBody.innerHTML = `<div class="dialog-grid">
      <div class="dialog-art">${art(card)}</div>
      <div class="dialog-info">
        <p class="eyebrow">Sample card · ${esc(card.element)}</p>
        <h2 id="dialog-title">${esc(card.name)}</h2>
        <p class="dialog-meta">${esc(card.set)} · ${esc(card.number)} · ${esc(card.rarity)}</p>
        <div class="dialog-price-row">
          <span class="dialog-price">${money(card.price)}</span>
          <span class="change ${cls(card.change90)}">${pct(card.change90)} <small>90d sample</small></span>
        </div>
        <div class="dialog-actions">
          ${watchBtn(card, watched, true)}
          ${ownBtn(card, owned, true)}
        </div>
        <dl class="dialog-stats">
          <div class="stat"><dt>30-day sample change</dt><dd class="${cls(card.change30)}">${pct(card.change30)}</dd></div>
          <div class="stat"><dt>90-day sample change</dt><dd class="${cls(card.change90)}">${pct(card.change90)}</dd></div>
          <div class="stat"><dt>90-day sample range</dt><dd>${money(card.low)} – ${money(card.high)}</dd></div>
        </dl>
        <div class="dialog-chart">
          <div class="chart-head"><span>Sample price path · 90 days</span><span>${card.rangePos.toFixed(0)}% up the range</span></div>
          ${chartSvg(card)}
          <div class="chart-labels"><span>90 days ago</span><span>60 days</span><span>30 days</span><span>Today</span></div>
        </div>
        <p class="dialog-note">This is a made-up sample card and sample price history. It is not a real card, quote or forecast.</p>
      </div>
    </div>`;
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    document.documentElement.classList.add("dialog-open");
  }

  function closeDialog() {
    if (!dialog) return;
    if (typeof dialog.close === "function" && dialog.open) dialog.close();
    else dialog.removeAttribute("open");
    document.documentElement.classList.remove("dialog-open");
  }

  if (dialog) {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) closeDialog();
    });
    dialog.addEventListener("close", () => document.documentElement.classList.remove("dialog-open"));
    dialog.addEventListener("cancel", () => document.documentElement.classList.remove("dialog-open"));
  }

  function renderCalc() {
    const keys = ["raw", "graded", "fee", "ship-out", "ship-back", "supplies", "market-pct", "market-fixed"];
    const values = {};
    for (const key of keys) {
      const input = el(`calc-${key}`);
      const number = Number(input.value);
      values[key] = input.value.trim() !== "" && Number.isFinite(number) && number >= 0 ? number : NaN;
    }
    const profitEl = el("calc-profit");
    const verdict = el("calc-verdict");
    const valid = keys.every((key) => Number.isFinite(values[key])) && values["market-pct"] < 100;
    if (!valid) {
      ["calc-sale", "calc-fees", "calc-net", "calc-cost", "calc-profit", "calc-roi", "calc-breakeven"]
        .forEach((id) => { el(id).textContent = "—"; });
      profitEl.className = "";
      verdict.textContent = "Enter non-negative numbers and a marketplace fee below 100%.";
      return;
    }
    const fees = values.graded * values["market-pct"] / 100 + values["market-fixed"];
    const net = values.graded - fees;
    const cost = values.raw + values.fee + values["ship-out"] + values["ship-back"] + values.supplies;
    const profit = net - cost;
    const roi = cost > 0 ? (profit / cost) * 100 : NaN;
    const breakeven = (cost + values["market-fixed"]) / (1 - values["market-pct"] / 100);
    el("calc-sale").textContent = money(values.graded);
    el("calc-fees").textContent = `− ${money(fees)}`;
    el("calc-net").textContent = money(net);
    el("calc-cost").textContent = money(cost);
    profitEl.textContent = `${profit < 0 ? "−" : profit > 0 ? "+" : ""}${money(Math.abs(profit))}`;
    profitEl.className = profit > 0 ? "pos" : profit < 0 ? "neg" : "";
    el("calc-roi").textContent = Number.isFinite(roi) ? pct(roi) : "—";
    el("calc-breakeven").textContent = money(breakeven);
    verdict.textContent = profit > 0
      ? "At these inputs, the graded sale covers the card, fees, postage, supplies and marketplace fee."
      : profit < 0
        ? "At these inputs, grading would lose money."
        : "At these inputs, this breaks even.";
  }

  document.addEventListener("click", (event) => {
    const closer = event.target.closest("[data-close-dialog]");
    if (closer) { closeDialog(); return; }
    const opener = event.target.closest("[data-open-card]");
    if (opener) { openCard(opener.dataset.openCard); return; }
    const watcher = event.target.closest("[data-watch]");
    if (watcher) { toggleWatch(watcher.dataset.watch); return; }
    const owner = event.target.closest("[data-own]");
    if (owner) { toggleOwn(owner.dataset.own); return; }
    const filter = event.target.closest(".filter-chip");
    if (filter) { state.filter = filter.dataset.filter; renderCatalogue(); }
  });

  el("card-search")?.addEventListener("input", (event) => {
    state.query = event.target.value;
    renderCatalogue();
  });
  el("sort-cards")?.addEventListener("change", (event) => {
    state.sort = event.target.value;
    renderCatalogue();
  });
  el("calc-form")?.addEventListener("input", renderCalc);
  el("calc-form")?.addEventListener("reset", () => window.setTimeout(renderCalc, 0));

  renderHero();
  renderCatalogue();
  renderDesk();
  renderCalc();
})();
