// Shell: routing, the orbiting hero, overlays and interactions.
//
// One render path: a route resolves data through store.js, views.js returns HTML,
// then the enhancers below attach behaviour. Nothing here writes to the database.

import * as S from "./store.js?v=20261219a";
import * as V from "./views.js?v=20261219a";

const main = () => document.getElementById("main");

const PAGE = 60;

const state = {
  route: "home",
  arg: "",
  // The catalogue is paged and filtered by the API, so these are request parameters.
  oppFilter: "all",
  oppOrder: "change",
  oppOffset: 0,
  oppView: "grid",
  collectionSort: "added",
  collectionFilter: "all",
  collectionView: "table",
  worthMaxRaw: 0,
  days: 0, // 0 = the whole archive; every range button sets its own value
};

const registry = new Map();
let chartPoints = [];
let chartDates = [];

function remember(cards) {
  for (const card of cards) if (card?.card_key) registry.set(card.card_key, card);
}

// ── routing ─────────────────────────────────────────────────────────────────

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [route, ...rest] = raw.split("/");
  return { route: route || "home", arg: decodeURIComponent(rest.join("/") || "") };
}

function setNav(route) {
  const active = route === "card" ? "opportunities" : route;
  document.querySelectorAll("[data-nav]").forEach((link) => {
    const on = link.dataset.nav === active;
    link.classList.toggle("is-active", on);
    if (on) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

// TCGdex has a handful of printings with no asset at the expected path. A broken hero
// is worse than a missing card, so the lead surfaces are built from artwork that
// actually loads. Results are cached for the session.
const artChecks = new Map();

function artLoads(card) {
  const src = card.image_url_large || card.image_url;
  if (!src) return Promise.resolve(false);
  if (artChecks.has(src)) return artChecks.get(src);
  const promise = new Promise((resolve) => {
    const probe = new Image();
    const finish = (ok) => resolve(ok);
    probe.onload = () => finish(true);
    probe.onerror = () => finish(false);
    probe.src = src;
    setTimeout(() => finish(probe.complete && probe.naturalWidth > 0), 3500);
  });
  artChecks.set(src, promise);
  return promise;
}

async function withUsableArt(cards, lead = 26) {
  const head = cards.slice(0, lead);
  const verdicts = await Promise.all(head.map(artLoads));
  const good = head.filter((_, index) => verdicts[index]);
  return [...good, ...cards.filter((card) => !head.includes(card))];
}

function pokemonFirst(cards) {
  // The discovery surfaces lead with Pokémon art; Trainers and Energy still exist in
  // the catalogue, they just do not open the page. The stored value is "Pokemon",
  // so normalise rather than trusting the accent.
  const isMon = (card) => String(card.supertype || "")
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "") === "Pokemon";
  const pokemon = cards.filter(isMon);
  const rest = cards.filter((card) => !isMon(card));
  return [...pokemon, ...rest];
}

async function render() {
  const { route, arg } = parseHash();
  state.route = route;
  state.arg = arg;
  setNav(route);

  try {
    const cards = await withUsableArt(pokemonFirst(await S.showcase()));
    remember(cards);

    if (route === "home") {
      const featured = pickFeatured(cards);
      remember(featured);
      const [summary, movers] = await Promise.all([
        S.catalogue({ limit: 0 }),
        S.movers(3),
      ]);
      main().innerHTML = V.home({ cards, featured, summary, movers });
      enhanceHero();
    } else if (route === "opportunities") {
      await renderCatalogue(arg);
    } else if (route === "card") {
      await renderCard(arg, cards);
    } else if (route === "buy") {
      // The hash carries the budget, so the address bar and the pressed chip agree:
      // #/buy, #/buy/25, #/buy/250.
      const budget = /^\d+$/.test(arg) ? Number(arg) : 100;
      const data = await S.buy(budget);
      remember(data.results || []);
      main().innerHTML = V.buyList(data, budget);
    } else if (route === "forecast") {
      const direction = arg === "sink" ? "sink" : "rise";
      const [report, list] = await Promise.all([S.forecast(), S.forecastCards(direction)]);
      main().innerHTML = V.forecastPage(report, list, direction);
    } else if (route === "grading") {
      // The hash carries the age rule, so the address bar, the pressed chip and the rows
      // cannot tell three stories: #/grading/7, #/grading/90, #/grading/any.
      const days = arg === "any" ? 0 : /^\d+$/.test(arg) ? Number(arg) : 30;
      const worth = await S.worthGrading(days, 120, state.worthMaxRaw || null);
      remember(worth.results || []);
      main().innerHTML = V.gradingRanking(worth, days, state.worthMaxRaw);
    } else if (route === "collection") {
      // The hash carries the owner's own chance of a 10, when they set one: #/collection/30.
      // With no number in the hash, each card uses the observed PSA 10 rate of its set,
      // so the address bar, the pressed chip and the numbers cannot disagree.
      const pct = Number(arg);
      const chance = arg && Number.isFinite(pct) && pct >= 1 && pct <= 99 ? pct / 100 : null;
      const data = await S.holdings(chance);
      remember(data.results || []);
      main().innerHTML = V.collectionPage(data, chance, {
        sort: state.collectionSort,
        filter: state.collectionFilter,
        view: state.collectionView,
      });
    } else if (route === "trending") {
      main().innerHTML = V.notBuilt("Trending", "Attention is not ingested from any source, so there are no mentions to rank.", "What it needs: mentions from videos and posts, with the date each was seen.");
    } else if (route === "social") {
      main().innerHTML = V.notBuilt("Social", "No creator or community source is connected.", "What it needs: a mention feed with provenance per claim.");
    } else if (route === "news") {
      main().innerHTML = V.notBuilt("News & releases", "No news feed or release calendar is ingested.", "What it needs: an RSS/announcement feed and a release calendar.");
    } else if (route === "about") {
      main().innerHTML = V.aboutPage();
    } else {
      location.replace("#/home");
      return;
    }
    window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });
    enhance();
  } catch (error) {
    main().innerHTML = `<div class="wrap" style="padding:120px 0"><div class="panel">
      <p class="eyebrow">Offline</p>
      <h2 class="section-title" style="margin:10px 0 12px">The catalogue did not answer.</h2>
      <p class="muted">${S.esc(error.message)}</p>
      <p class="tiny" style="margin-top:14px">The API serves this page, so if you are seeing this the database or the server is down. Start it with <code>.venv/Scripts/python.exe scripts/serve_api.py</code> and reload.</p>
      <button class="btn btn--ghost btn--sm" style="margin-top:18px" onclick="location.reload()">Try again</button>
    </div></div>`;
  }
}

async function renderCard(key, cards) {
  let card;
  try {
    card = await S.card(key);
  } catch {
    main().innerHTML = `<div class="wrap" style="padding:120px 0"><div class="panel">
      <p class="eyebrow">Not found</p>
      <h2 class="section-title" style="margin:10px 0">That card is not in the catalogue.</h2>
      <a class="btn btn--ghost btn--sm" style="margin-top:16px" href="#/opportunities">Back to opportunities</a>
    </div></div>`;
    return;
  }

  let payload = null;
  try {
    payload = await S.series(key, state.days);
  } catch {
    payload = null; // 404: no mapped printing yet. The view says so.
  }

  const primary = S.primarySeries(payload, card.headline_product_id);
  const comps = cards
    .filter((entry) => entry.card_key !== card.card_key)
    .sort((a, b) => {
      const sameSet = (b.set_id === card.set_id) - (a.set_id === card.set_id);
      return sameSet || (a.rarity === card.rarity ? -1 : 1);
    })
    .slice(0, 6);
  card._comps = comps;
  remember(comps);

  chartPoints = primary ? primary.points.map((point) => point.market) : [];
  chartDates = primary ? primary.points.map((point) => point.date) : [];

  main().innerHTML = V.cardPage(card, { series: primary, days: state.days });
  enhanceChart(card);
}

function pickFeatured(cards) {
  if (!cards.length) return [];
  const picks = [];
  const step = Math.max(1, Math.floor(cards.length / 9));
  for (let i = 0; i < cards.length && picks.length < 9; i += step) picks.push(cards[i]);
  return picks;
}

// The catalogue route: one API page of the whole catalogue. "Every card" is the
// database's count, not the count of a selection that happened to load.
async function renderCatalogue(arg) {
  // The hash owns the filter: #/opportunities/under25. Choosing a chip rewrites it, so
  // the address bar, the pressed chip and the rows can never tell three stories. A
  // bare number in the hash is a page offset; an empty arg (a re-render) changes
  // neither, which is what keeps the filter when you page.
  if (V.isCatalogueFilter(arg)) {
    if (state.oppFilter !== arg) state.oppOffset = 0;
    state.oppFilter = arg;
  } else if (arg === "") {
    // A bare #/opportunities means no filter: that is how the "Every card" chip and a
    // hand-edited URL land here. Paging the unfiltered list re-renders with an empty
    // arg too, so only a real change resets the window.
    if (state.oppFilter !== "all") {
      state.oppFilter = "all";
      state.oppOffset = 0;
    }
  } else if (/^\d+$/.test(arg)) {
    state.oppOffset = Number(arg);
  }
  const data = await S.catalogue({
    offset: state.oppOffset,
    limit: PAGE,
    filter: state.oppFilter,
    order: state.oppOrder,
  });
  remember(data.results);
  main().innerHTML = V.catalogue(data, state);
}

// ── hero ────────────────────────────────────────────────────────────────────

function enhanceHero() {
  const stage = document.getElementById("orbit");
  if (!stage) return;

  const nodes = [...stage.querySelectorAll(".orbit-card")];
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const size = () => {
    const width = stage.clientWidth || window.innerWidth;
    const cardWidth = width < 620 ? 92 : width < 900 ? 106 : width < 1200 ? 118 : 124;
    stage.style.setProperty("--cw", `${cardWidth}px`);
    // Wide and tall enough that the ring's hole clears the headline and the buttons.
    stage.dataset.rx = String(Math.max(190, Math.min(width * 0.4, 560)));
    stage.dataset.ry = String(Math.max(105, Math.min(250, width * 0.4 * 0.55)));
  };
  size();
  window.addEventListener("resize", size, { passive: true });

  let angle = 0;
  let speed = 0.075;
  let paused = false;
  let last = performance.now();

  const place = () => {
    const rx = Number(stage.dataset.rx) || 460;
    const ry = Number(stage.dataset.ry) || 220;
    nodes.forEach((node, index) => {
      const theta = angle + (index * Math.PI * 2) / nodes.length;
      const x = Math.cos(theta) * rx;
      // Nudge the ring down so its lower arc passes under the call-to-action row
      // instead of through it.
      const y = Math.sin(theta) * ry + Math.min(58, ry * 0.2);
      const depth = (Math.sin(theta) + 1) / 2;
      const scale = 0.5 + depth * 0.56;
      const yaw = -Math.cos(theta) * 26;
      // Cards crossing the headline pass behind it: they dim toward the copy rather
      // than fighting the text for contrast.
      const narrow = (stage.clientWidth || window.innerWidth) < 720;
      const clearBoxX = narrow ? 235 : 360;
      const clearBoxY = narrow ? 155 : 190;
      const clear = Math.min(1, Math.max(0, Math.hypot(x / clearBoxX, y / clearBoxY) - 0.2));
      const opacity = (0.3 + depth * 0.7) * (0.08 + clear * 0.92);
      node.style.transform = `translate(-50%, -50%) translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) scale(${scale.toFixed(3)}) rotateY(${yaw.toFixed(1)}deg) rotateX(7deg)`;
      node.style.zIndex = String(10 + Math.round(depth * 100));
      node.style.opacity = opacity.toFixed(2);
      node.style.filter = `blur(${((1 - depth) * 0.8).toFixed(2)}px) drop-shadow(0 ${(14 + depth * 26).toFixed(0)}px ${(22 + depth * 32).toFixed(0)}px rgba(0,0,0,.55))`;
    });
  };

  // A 390px hero has no room for a ring: the copy fills it. On phones the cards become
  // a still fan behind the headline instead of a carousel that collides with it.
  const fan = () => {
    const slots = [
      { x: -118, y: 34, r: -17, s: 0.66, o: 0.5 },
      { x: 0, y: -40, r: 0, s: 0.86, o: 0.72 },
      { x: 118, y: 34, r: 17, s: 0.66, o: 0.5 },
      { x: -60, y: 76, r: -8, s: 0.56, o: 0.34 },
      { x: 60, y: 76, r: 8, s: 0.56, o: 0.34 },
    ];
    nodes.forEach((node, index) => {
      const slot = slots[index];
      if (!slot) { node.style.display = "none"; return; }
      node.style.display = "";
      node.style.transform = `translate(-50%, -50%) translate3d(${slot.x}px, ${slot.y}px, 0) scale(${slot.s}) rotate(${slot.r}deg)`;
      node.style.opacity = String(slot.o);
      node.style.zIndex = String(20 + index);
      node.style.filter = "drop-shadow(0 16px 28px rgba(0,0,0,.6))";
    });
  };

  if ((stage.clientWidth || window.innerWidth) < 720) {
    fan();
    window.addEventListener("resize", fan, { passive: true });
    dust(reduce);
    return;
  }

  // Place once synchronously: a backgrounded tab never fires rAF, and stacking every
  // card in the middle until it does is worse than a still ring.
  place();

  if (reduce) {
    // Static placement only.
  } else {
    const tick = (now) => {
      const dt = Math.min(64, now - last);
      last = now;
      const target = paused ? 0.012 : 0.075;
      speed += (target - speed) * 0.06;
      angle += (dt / 1000) * speed;
      place();
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  for (const node of nodes) {
    node.addEventListener("pointerenter", () => { paused = true; });
    node.addEventListener("pointerleave", () => { paused = false; });
    node.addEventListener("focus", () => { paused = true; });
    node.addEventListener("blur", () => { paused = false; });
  }

  const hero = document.querySelector(".hero");
  hero?.addEventListener("pointermove", (event) => {
    if (reduce) return;
    stage.style.setProperty("--mx", ((event.clientX / window.innerWidth) - 0.5).toFixed(3));
    stage.style.setProperty("--my", ((event.clientY / window.innerHeight) - 0.5).toFixed(3));
  }, { passive: true });

  dust(reduce);
}

function dust(reduce) {
  const canvas = document.getElementById("dust");
  if (!canvas) return;
  const context = canvas.getContext("2d");
  let width = 0;
  let height = 0;
  let particles = [];

  const resize = () => {
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    particles = Array.from({ length: width < 700 ? 26 : 52 }, () => ({
      x: Math.random() * width,
      y: Math.random() * height,
      r: 0.6 + Math.random() * 1.6,
      vx: (Math.random() - 0.5) * 0.09,
      vy: -0.05 - Math.random() * 0.12,
      a: 0.06 + Math.random() * 0.18,
    }));
  };
  resize();
  window.addEventListener("resize", resize, { passive: true });

  if (reduce) {
    context.clearRect(0, 0, width, height);
    return;
  }

  const frame = () => {
    context.clearRect(0, 0, width, height);
    for (const particle of particles) {
      particle.x += particle.vx;
      particle.y += particle.vy;
      if (particle.y < -10) particle.y = height + 10;
      if (particle.x < -10) particle.x = width + 10;
      if (particle.x > width + 10) particle.x = -10;
      context.beginPath();
      context.arc(particle.x, particle.y, particle.r, 0, Math.PI * 2);
      context.fillStyle = `rgba(230, 228, 255, ${particle.a})`;
      context.fill();
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

// ── post-render behaviour ───────────────────────────────────────────────────

let observer = null;

// The card page is lit from the card: sample the artwork's border (the card's type
// band) and hand the hue to CSS. Cross-origin probes are allowed by the TCGdex CDN;
// if sampling fails the template's hash hue stays in place.
function enhanceCardAtmos() {
  const hero = document.querySelector(".detail-hero");
  const shown = hero?.querySelector(".detail-art img");
  if (!hero || !shown || !shown.src) return;

  const probe = new Image();
  probe.crossOrigin = "anonymous";

  const sample = () => {
    try {
      const width = 56;
      const height = Math.max(8, Math.round((56 * probe.naturalHeight) / probe.naturalWidth)) || 78;
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      context.drawImage(probe, 0, 0, width, height);
      const { data } = context.getImageData(0, 0, width, height);

      const ring = Math.min(width, height) * 0.1;
      const buckets = new Array(24).fill(0);
      for (let y = 0; y < height; y += 1) {
        for (let x = 0; x < width; x += 1) {
          const edge = Math.min(x, y, width - 1 - x, height - 1 - y) <= ring;
          // The border carries the card's type colour; the artwork above the text box
          // carries its light. Trainers have a grey border, so the art has to count too.
          const weight = (edge ? 2.2 : 1) * (y < height * 0.62 ? 1.3 : 0.55);
          const i = (y * width + x) * 4;
          const r = data[i] / 255;
          const g = data[i + 1] / 255;
          const b = data[i + 2] / 255;
          const max = Math.max(r, g, b);
          const min = Math.min(r, g, b);
          const l = (max + min) / 2;
          if (l < 0.14 || l > 0.9 || max === min) continue;
          const saturation = l > 0.5 ? (max - min) / (2 - max - min) : (max - min) / (max + min);
          if (saturation < 0.2) continue;
          let hue = max === r
            ? ((g - b) / (max - min)) % 6
            : max === g ? (b - r) / (max - min) + 2 : (r - g) / (max - min) + 4;
          hue *= 60;
          if (hue < 0) hue += 360;
          buckets[Math.floor(hue / 15) % 24] += saturation * (1 - Math.abs(l - 0.5) * 1.4) * weight;
        }
      }

      const best = buckets.indexOf(Math.max(...buckets));
      if (!buckets[best]) return;
      // Average the winning bucket and its neighbours, circularly, so the light does
      // not jump between two adjacent bins.
      let x = 0;
      let y = 0;
      let total = 0;
      for (let offset = -1; offset <= 1; offset += 1) {
        const index = (best + offset + 24) % 24;
        const weight = buckets[index];
        const angle = (index * 15 + 7.5) * (Math.PI / 180);
        x += Math.cos(angle) * weight;
        y += Math.sin(angle) * weight;
        total += weight;
      }
      if (!total) return;
      const hue = ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
      hero.style.setProperty("--h", hue.toFixed(0));
      hero.style.setProperty("--s", "72%");
    } catch {
      // Tainted canvas or a decoding failure: keep the fallback hue already applied.
    }
  };

  probe.addEventListener("load", sample, { once: true });
  probe.src = shown.currentSrc || shown.src;
}

function enhance() {
  // Scroll snapping can pull a freshly rendered rail a few dozen pixels sideways, so
  // the first card lines up with nothing. Start every rail at its true origin.
  document.querySelectorAll(".rail-track").forEach((track) => { track.scrollLeft = 0; });
  enhanceCardAtmos();

  document.querySelectorAll(".grid-cards .ct, .picks-grid .pick-feature, .signal-card").forEach((node) => {
    const m = node.querySelector("img");
    if (m && !m.complete) node.classList.add("is-loading");
  });

  if (observer) observer.disconnect();
  if ("IntersectionObserver" in window && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-in");
          observer.unobserve(entry.target);
        }
      }
    }, { threshold: 0.12, rootMargin: "0px 0px -40px" });
    document.querySelectorAll(".reveal").forEach((node) => observer.observe(node));
  } else {
    document.querySelectorAll(".reveal").forEach((node) => node.classList.add("is-in"));
  }

  // The chance of a 10 is a number the owner sets, so Enter applies it as the button does.
  const chanceInput = document.getElementById("chance-input");
  if (chanceInput) {
    chanceInput.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      // An empty box means the observed rates, not a silent 30%.
      const typed = String(chanceInput.value || "").trim();
      if (!typed) {
        if (location.hash === "#/collection") render();
        else location.hash = "#/collection";
        return;
      }
      const pct = Math.min(99, Math.max(1, Number(typed)));
      if (location.hash === `#/collection/${pct}`) render();
      else location.hash = `#/collection/${pct}`;
    });
  }

  updateWatchBadge();
}

function enhanceChart(card) {
  const wrap = document.querySelector("[data-chart-wrap]");
  const tip = document.querySelector("[data-chart-tip]");
  if (!wrap || !tip) return;

  wrap.addEventListener("pointermove", (event) => {
    const rect = wrap.getBoundingClientRect();
    const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    const index = Math.round(fraction * (chartPoints.length - 1));
    const value = chartPoints[index];
    if (value === undefined) return;
    tip.innerHTML = `<b>${S.money(value)}</b><br><span style="color:var(--muted-2)">${S.esc(chartDates[index] || "")}</span>`;
    tip.style.left = `${(index / Math.max(1, chartPoints.length - 1)) * 100}%`;
    tip.style.top = "36px";
    tip.style.opacity = "1";
  });
  wrap.addEventListener("pointerleave", () => { tip.style.opacity = "0"; });

  document.querySelectorAll("[data-range]").forEach((button) => {
    button.addEventListener("click", () => {
      const days = Number(button.dataset.range);
      if (days === state.days) return;
      state.days = days;
      render();
    });
  });
}

// ── my cards ────────────────────────────────────────────────────────────────

// The site's only write. The button is one card: press it, and the database says whether
// the card is yours. Nothing about the card itself is written.
// ── PSA spec picker (card page) ───────────────────────────────────────────────

async function specFindCard(key, button) {
  const box = document.querySelector("[data-spec-list]");
  if (!box) return;
  button.disabled = true;
  box.innerHTML = `<p class="tiny" style="margin-top:8px">Asking PSA…</p>`;
  try {
    const data = await S.psaSpecs(key);
    const rows = data.results || [];
    if (!rows.length) {
      const hidden = Number(data.hidden || 0);
      box.innerHTML = `<p class="tiny" style="margin-top:8px">PSA returned no card from this set for “${S.esc(data.query || "")}”${hidden ? `; ${hidden} came back from other sets and are not candidates` : ""}. Nothing is stored.</p>`;
      return;
    }
    const hidden = Number(data.hidden || 0);
    box.innerHTML = `<p class="tiny" style="margin-top:8px">PSA returned ${rows.length} spec${rows.length === 1 ? "" : "s"} from this set${hidden ? ` (${hidden} from other sets hidden)` : ""}. Pick the one that matches your card:</p>`
      + rows.map((row) => `<label class="tiny" style="display:flex;gap:8px;align-items:flex-start;margin-top:6px;cursor:pointer"><input type="radio" name="psa-spec" value="${S.esc(String(row.spec_id))}" data-spec-label="${S.esc(row.label)}"><span><b>${S.esc(String(row.spec_id))}</b> · ${S.esc(row.label)}</span></label>`).join("")
      + `<button class="btn btn--sm" style="margin-top:10px" data-spec-use="${S.esc(key)}">Use this spec</button>`;
  } catch (error) {
    box.innerHTML = `<p class="tiny" style="margin-top:8px">${S.esc(String(error.message || error))}</p>`;
  } finally {
    button.disabled = false;
  }
}

async function useSpec(key) {
  const box = document.querySelector("[data-spec-list]");
  const picked = document.querySelector('input[name="psa-spec"]:checked');
  if (!picked) {
    toast("Pick one spec first");
    return;
  }
  if (box) box.innerHTML = `<p class="tiny" style="margin-top:8px">Reading that spec from PSA…</p>`;
  try {
    const result = await S.chooseSpec(key, picked.value, picked.dataset.specLabel);
    toast(`Spec ${result.spec_id} stored: ${(Number(result.rate) * 100).toFixed(1)}% of ${Number(result.graded_total).toLocaleString("en-US")} are 10s`);
    if (state.route === "card") render();
  } catch (error) {
    if (box) box.innerHTML = `<p class="tiny" style="margin-top:8px">${S.esc(String(error.message || error))}</p>`;
  }
}

// Postage to the grader is the one input no source publishes, so it is saved straight from
// the page. One box per company: a card can have a PSA ladder and a CGC ladder, and each
// needs its own leg. The plans are read again after the save: each verdict now includes it.
async function savePostage(company) {
  const input = document.querySelector(`[data-postage-input="${CSS.escape(company)}"]`);
  const typed = String(input?.value || "").trim().replace(/[$,\s]/g, "");
  const amount = Number(typed);
  if (!typed || !Number.isFinite(amount) || amount < 0) {
    toast("Type what you pay to ship one card, in dollars", true);
    return;
  }
  try {
    const saved = await S.setPostage(company, amount);
    toast(`Postage to ${company} set: $${amount.toFixed(2)}${saved.to_grader?.set_on ? `, recorded ${saved.to_grader.set_on}` : ""}`);
    render();
  } catch (error) {
    toast(`That did not save: ${error.message}`, true);
  }
}

let backupUploadBusy = false;

async function uploadBackupFile(file, input = null) {
  if (!file || backupUploadBusy) return;
  backupUploadBusy = true;
  const button = document.querySelector("[data-backup-upload]");
  if (button) {
    button.disabled = true;
    button.textContent = "Restoring…";
  }
  try {
    let payload;
    try {
      payload = JSON.parse(await file.text());
    } catch {
      throw new Error("That file is not valid JSON.");
    }
    if (!payload || !Array.isArray(payload.holdings)) {
      throw new Error("That file is not a CardSignal collection backup.");
    }
    const result = await S.restoreHoldings(payload);
    const added = Number(result.restored || 0);
    const missing = Number(result.missing_catalogue || 0);
    const total = Number(result.total || 0);
    let message = added
      ? `Restored ${added} card${added === 1 ? "" : "s"}.`
      : "No new cards were added.";
    if (missing) message += ` ${missing} card${missing === 1 ? " is" : "s are"} not in this catalogue.`;
    message += ` Collection now has ${total} card${total === 1 ? "" : "s"}.`;
    toast(message);
    render();
  } catch (error) {
    toast(error.message || "The backup could not be restored.");
  } finally {
    backupUploadBusy = false;
    if (input) input.value = "";
    if (button) {
      button.disabled = false;
      button.textContent = "Upload backup";
    }
  }
}

const ownPending = new Set();

async function toggleOwned(key, owned, button = null) {
  if (ownPending.has(key) || button?.disabled) return;
  ownPending.add(key);
  if (button) button.disabled = true;
  try {
    await S.setOwned(key, owned);
    document.querySelectorAll(`[data-own="${CSS.escape(key)}"]`).forEach((node) => {
      node.dataset.owned = owned ? "1" : "0";
      node.classList.toggle("is-on", owned);
      if (node.dataset.name && node.hasAttribute("aria-label")) {
        node.setAttribute("aria-label", `${owned ? "Remove" : "Add"} ${node.dataset.name} ${owned ? "from" : "to"} my cards`);
      }
      // A card page says the whole sentence; a tile or a row says the short word.
      node.textContent = node.dataset.removeOnly === "1"
        ? "Remove"
        : owned
          ? node.dataset.ownOn || "In my cards"
          : node.dataset.ownOff || "I own this";
    });
    toast(owned ? "Added to your cards" : "Removed from your cards");
    if (state.route === "collection") render();
  } catch (error) {
    toast(`That did not save: ${error.message}`, true);
  } finally {
    ownPending.delete(key);
    if (button) button.disabled = false;
  }
}

// ── watchlist and on-site alerts ────────────────────────────────────────────

const RULE_OPTIONS = [
  ["price_above", "Price at or above ($)"],
  ["price_below", "Price at or below ($)"],
  ["move_30_up", "30-print rise of at least (%)"],
  ["move_30_down", "30-print fall of at least (%)"],
  ["move_90_up", "90-print rise of at least (%)"],
  ["move_90_down", "90-print fall of at least (%)"],
  ["direction_change", "Predicted direction changes"],
];

function setBadge(ids, count) {
  for (const id of ids) {
    const badge = document.getElementById(id);
    if (!badge) continue;
    badge.hidden = count === 0;
    badge.textContent = count > 9 ? "9+" : String(count);
  }
}

function updateWatchBadge() {
  setBadge(["watch-count", "menu-watch-count"], S.watchlist().length);
}

function updateAlertBadge() {
  setBadge(["alert-count", "menu-alert-count"], Number(S.alertsData()?.triggered || 0));
}

function reflectWatch(key, on) {
  const name = registry.get(key)?.name;
  document.querySelectorAll(`[data-watch="${CSS.escape(key)}"]`).forEach((node) => {
    node.classList.toggle("is-on", on);
    node.setAttribute("aria-pressed", String(on));
    if (node.classList.contains("ct__watch")) {
      node.setAttribute("aria-label", `${on ? "Remove" : "Add"} ${name ? `${name} ` : ""}${on ? "from" : "to"} watchlist`);
    } else {
      const label = node.querySelector("[data-watch-label]");
      if (label) label.textContent = on ? "Saved to watchlist" : "Add to watchlist";
      else node.textContent = on ? "Saved to watchlist" : "Add to watchlist";
    }
  });
}

async function refreshAlerts(force = false) {
  try {
    await S.loadAlerts(force);
  } catch {
    // The badge keeps its last known state; the page itself is still usable.
  }
  updateAlertBadge();
  renderAlerts();
}

function renderAlerts() {
  const pop = document.getElementById("pop-alerts");
  const hadFocus = pop?.contains(document.activeElement);
  const body = document.getElementById("alert-body");
  const note = document.getElementById("alert-note");
  if (!body) return;
  const data = S.alertsData();
  if (!data) {
    body.innerHTML = `<ul class="pop-list"><li><b>Alerts unavailable</b><span>The watchlist API did not answer.</span></li></ul>`;
    refocusOverlay(pop, hadFocus);
    return;
  }
  const active = data.results || [];
  if (!active.length) {
    const rules = Number(data.total_rules || 0);
    body.innerHTML = `<ul class="pop-list"><li><b>No alert is met right now.</b><span>${rules
      ? `${S.num(rules)} rule${rules === 1 ? "" : "s"} watched, none met at the newest stored signal.`
      : "Add a price level, a 30/90-print move or a predicted direction change from your watchlist."}</span></li></ul>`;
  } else {
    body.innerHTML = `<ul class="pop-list">${active.map((rule) => `
      <li>
        <a href="#/card/${encodeURIComponent(rule.card_key)}" data-close style="color:inherit;text-decoration:none">
          <b>${S.esc(rule.name)} · ${S.esc(rule.condition_text)}</b>
          <span>${S.esc(rule.summary)}</span>
        </a>
      </li>`).join("")}</ul>`;
  }
  if (note) {
    const checked = data.evaluated_at ? `Checked ${data.evaluated_at}` : "Checked";
    const rules = Number(data.total_rules || 0);
    note.textContent = `${checked} against the newest stored signal${rules ? ` · ${rules} rule${rules === 1 ? "" : "s"}` : ""}. Shown only on this site; nothing is emailed.`;
  }
  refocusOverlay(pop, hadFocus);
}

function quoteLine(card) {
  if (card.price === null || card.price === undefined) return "No USD marketplace price is stored for this card.";
  const when = card.asof ? ` on ${card.asof}` : "";
  return `${S.money(card.price)}${when} · 30p ${S.pct(card.change_30)} · 90p ${S.pct(card.change_90)}`;
}

function forecastLine(forecast) {
  if (!forecast) return "";
  if (forecast.status === "published" || forecast.status === "no_call") {
    const label = forecast.direction_label || "No clear direction";
    const chance = Number(forecast.probability_rise);
    const chanceText = Number.isFinite(chance) ? ` · ${(chance * 100).toFixed(1)}% chance of rise` : "";
    const when = forecast.asof ? ` · data ${forecast.asof}` : "";
    return `Forecast over 90 days: ${label}${chanceText}${when}.`;
  }
  if (forecast.status === "not_built") return "Forecast: no model is built yet.";
  return `Forecast: no prediction.${forecast.reason ? ` ${forecast.reason}` : ""}`;
}

async function renderWatchlist(force = true) {
  const body = document.getElementById("watch-body");
  if (!body) return;
  const sheet = document.getElementById("sheet-watchlist");
  const hadFocus = sheet?.contains(document.activeElement);
  try {
    await S.loadWatchlist(force);
  } catch (error) {
    body.innerHTML = `<p class="watch-empty">The watchlist did not load: ${S.esc(error.message)}</p>`;
    refocusOverlay(sheet, hadFocus);
    return;
  }
  const list = S.watchlist();
  if (!list.length) {
    body.innerHTML = `<p class="watch-empty">Nothing saved yet. Tap the heart on any card to add it here. Then set a price level, a 30/90-print move or a predicted direction change on a saved card.</p>`;
    refocusOverlay(sheet, hadFocus);
    return;
  }
  body.innerHTML = list.map((card) => `
    <div class="watch-row">
      <img src="${S.esc(card.image_url || "")}" alt="" loading="lazy">
      <div class="watch-meta">
        <div class="watch-head">
          <div class="watch-title">
            <b>${S.esc(card.name)}</b>
            <span>${S.esc(card.set_name || card.set_id || "")} · ${S.esc(card.local_id || "")}</span>
          </div>
          <span class="watch-actions">
            <a class="tiny" href="#/card/${encodeURIComponent(card.card_key)}" aria-label="Open ${S.esc(card.name)}">Open</a>
            <button class="watch-remove" data-unwatch="${S.esc(card.card_key)}" aria-label="Remove ${S.esc(card.name)} from watchlist">Remove</button>
          </span>
        </div>
        <span class="watch-quote">${S.esc(quoteLine(card))}</span>
        <span class="watch-forecast ${card.forecast?.direction ? `is-${S.esc(card.forecast.direction)}` : "is-refused"}">${S.esc(forecastLine(card.forecast))}</span>
        <div class="watch-rules">
          ${(card.alerts || []).map((rule) => `
            <div class="watch-rule ${rule.triggered ? "is-on" : ""}">
              <span>${S.esc(rule.condition_text)} · ${rule.triggered ? "met" : "not met"}${rule.reason ? ` (${S.esc(rule.reason)})` : ` · current ${S.esc(rule.value_text || "—")}`}</span>
              <button class="watch-remove" data-remove-rule="${rule.rule_id}" aria-label="Remove alert for ${S.esc(card.name)}: ${S.esc(rule.condition_text)}">Remove</button>
            </div>`).join("")}
        </div>
        <div class="watch-new-rule">
          <select data-rule-kind="${S.esc(card.card_key)}" aria-label="Alert kind for ${S.esc(card.name)}">
            ${RULE_OPTIONS.map(([value, label]) => `<option value="${value}">${S.esc(label)}</option>`).join("")}
          </select>
          <input type="number" step="any" min="0" inputmode="decimal" placeholder="Value" data-rule-threshold="${S.esc(card.card_key)}" aria-label="Alert threshold for ${S.esc(card.name)}">
          <button class="btn btn--ghost btn--sm" data-rule-add="${S.esc(card.card_key)}" aria-label="Add alert for ${S.esc(card.name)}">Add alert</button>
        </div>
      </div>
    </div>`).join("");
  refocusOverlay(sheet, hadFocus);
}

const watchPending = new Set();

async function setWatch(key, on, button = null) {
  if (watchPending.has(key) || button?.disabled) return;
  watchPending.add(key);
  if (button) button.disabled = true;
  try {
    await S.setWatched(key, on);
    reflectWatch(key, on);
    updateWatchBadge();
    await refreshAlerts(true);
    await renderWatchlist(false);
    toast(on ? "Saved to your watchlist" : "Removed from your watchlist");
  } catch (error) {
    toast(`That did not save: ${error.message}`, true);
  } finally {
    watchPending.delete(key);
    if (button) button.disabled = false;
  }
}

function syncRuleField(row) {
  const select = row?.querySelector("[data-rule-kind]");
  const input = row?.querySelector("[data-rule-threshold]");
  if (!select || !input) return;
  const noThreshold = select.value === "direction_change";
  input.hidden = noThreshold;
  input.disabled = noThreshold;
  if (noThreshold) input.value = "";
  row.querySelector(".watch-new-rule")?.classList.toggle("is-no-threshold", noThreshold);
}

async function addRuleFromRow(button) {
  if (!button || button.disabled) return;
  const key = button.dataset.ruleAdd;
  const row = button.closest(".watch-row");
  const kind = row?.querySelector("[data-rule-kind]")?.value;
  const input = row?.querySelector("[data-rule-threshold]");
  let threshold = null;
  if (kind !== "direction_change") {
    const raw = String(input?.value || "").trim().replace(/[$,\s%]/g, "");
    threshold = Number(raw);
    if (!raw || !Number.isFinite(threshold) || threshold <= 0) {
      toast("Type a level above zero", true);
      return;
    }
  }
  button.disabled = true;
  try {
    await S.addAlert(key, kind, threshold);
    await renderWatchlist(true);
    await refreshAlerts(true);
    toast("Alert rule saved");
  } catch (error) {
    toast(`That did not save: ${error.message}`, true);
  } finally {
    button.disabled = false;
  }
}

async function removeRule(ruleId, button = null) {
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try {
    await S.removeAlert(ruleId);
    await renderWatchlist(true);
    await refreshAlerts(true);
    toast("Alert rule removed");
  } catch (error) {
    toast(`That did not remove: ${error.message}`, true);
  } finally {
    if (button) button.disabled = false;
  }
}

// ── overlays ────────────────────────────────────────────────────────────────

const overlays = {
  search: () => document.getElementById("modal-search"),
  ask: () => document.getElementById("sheet-ask"),
  watchlist: () => document.getElementById("sheet-watchlist"),
  menu: () => document.getElementById("sheet-menu"),
  alerts: () => document.getElementById("pop-alerts"),
  profile: () => document.getElementById("pop-profile"),
};
const FOCUSABLE_SELECTOR = "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex=\"-1\"])";
let overlayReturnFocus = null;

function overlayNode() {
  for (const get of Object.values(overlays)) {
    const node = get();
    if (node && !node.hidden) return node;
  }
  return null;
}

function focusableIn(root) {
  return [...root.querySelectorAll(FOCUSABLE_SELECTOR)].filter((node) => !node.hidden && node.getClientRects().length > 0);
}

function focusOverlay(node) {
  const scope = node.querySelector(".sheet-panel, .modal-card") || node;
  const target = focusableIn(scope)[0] || scope;
  if (target === scope && !scope.hasAttribute("tabindex")) scope.setAttribute("tabindex", "-1");
  target.focus({ preventScroll: true });
}

function refocusOverlay(node, hadFocus) {
  if (hadFocus && node && !node.hidden && !node.contains(document.activeElement)) focusOverlay(node);
}

function restoreOverlayFocus() {
  const target = overlayReturnFocus;
  overlayReturnFocus = null;
  if (target instanceof HTMLElement && target.isConnected && target.getClientRects().length > 0) {
    target.focus({ preventScroll: true });
  } else {
    document.getElementById("main")?.focus({ preventScroll: true });
  }
}

function rememberReturnFocus(trigger) {
  const source = trigger || document.activeElement;
  if (source instanceof Element && source.closest(".sheet, .modal, .popover")) {
    if (!overlayReturnFocus) overlayReturnFocus = document.querySelector(".nav-burger");
    return;
  }
  if (source instanceof HTMLElement && source !== document.body) overlayReturnFocus = source;
}

function closeOverlays(except = "") {
  document.querySelector(".nav-burger")?.setAttribute("aria-expanded", "false");
  let closed = false;
  for (const [name, get] of Object.entries(overlays)) {
    if (name === except) continue;
    const node = get();
    if (node && !node.hidden) {
      node.hidden = true;
      closed = true;
    }
  }
  if (closed && !except) restoreOverlayFocus();
}

function openOverlay(name, trigger = null) {
  const node = overlays[name]?.();
  if (!node) return;
  if (!node.hidden && trigger && trigger === overlayReturnFocus) {
    closeOverlays();
    return;
  }
  rememberReturnFocus(trigger);
  closeOverlays(name);
  node.hidden = false;
  if (name === "menu") document.querySelector(".nav-burger")?.setAttribute("aria-expanded", "true");
  focusOverlay(node);
  if (name === "watchlist") renderWatchlist(true);
  if (name === "alerts") refreshAlerts(true);
}

// ── search ──────────────────────────────────────────────────────────────────

let searchTimer = null;

function searchRender(rows, query) {
  const body = document.getElementById("search-results");
  if (!body) return;
  if (!rows.length) {
    body.innerHTML = `<p class="search-hint">No card matches “${S.esc(query)}”. Try a Pokémon name, a set code, or a card number like “85/124”.</p>`;
    return;
  }
  // The row opens the card; the button beside it marks the card as owned without
  // leaving the search. The two are siblings, so a press cannot open the card.
  body.innerHTML = rows.map((card) => `
    <div class="search-row">
      <a class="search-hit" href="#/card/${encodeURIComponent(card.card_key)}" data-close>
        <img src="${S.esc(card.image_url || "")}" alt="" loading="lazy">
        <span>
          <b>${S.esc(card.name)}</b>
          <span>${S.esc(card.set_name || card.set_id)} · ${S.esc(card.local_id)}${card.printed_total ? `/${S.esc(card.printed_total)}` : ""}${card.variant && card.variant !== "normal" ? ` · ${S.esc(S.variantLabel(card.variant))}` : ""}</span>
          ${card.observed_price ? `<span class="search-price">${S.fmt(card.observed_price, card.observed_currency)}${card.observed_measure === "guide" ? " · guide, ungraded" : ""}</span>` : ""}
        </span>
      </a>
      ${V.ownButton(card, "own-mini", "Own", "Owned")}
    </div>`).join("");
}

function searchInput(value) {
  const query = value.trim();
  const body = document.getElementById("search-results");
  if (query.length < 2) {
    if (body) body.innerHTML = `<p class="search-hint">Try “Umbreon”, “151”, “Charizard ex” or a card number like “85/124”.</p>`;
    return;
  }
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    try {
      const { results } = await S.search(query, 9);
      remember(results);
      searchRender(results, query);
    } catch {
      if (body) body.innerHTML = `<p class="search-hint">Search is unavailable — the catalogue API did not answer.</p>`;
    }
  }, 170);
}

// ── ask ai ──────────────────────────────────────────────────────────────────

let askBusy = false;

function askSourcesHtml(sources) {
  const rows = Array.isArray(sources) ? sources : [];
  if (!rows.length) return "";
  const links = rows.map((source) => {
    if (source.card_key) {
      return `<a href="#/card/${encodeURIComponent(source.card_key)}" data-close>${S.esc(source.label || source.card_key)}</a>`;
    }
    return S.esc(source.label || "");
  }).filter(Boolean);
  return links.length ? `<p class="tiny" style="margin-top:10px">Sources: ${links.join(" · ")}</p>` : "";
}

async function askReply(question) {
  const log = document.getElementById("ask-log");
  const clean = String(question || "").trim();
  if (!log || !clean || askBusy) return;

  askBusy = true;
  const form = document.getElementById("ask-form");
  const input = document.getElementById("ask-input");
  const button = form?.querySelector("button[type=submit]");
  if (input) input.disabled = true;
  if (button) {
    button.disabled = true;
    button.textContent = "Thinking…";
  }
  log.insertAdjacentHTML("beforeend", `<div class="msg msg--me">${S.esc(clean)}</div>`);
  const pending = document.createElement("div");
  pending.className = "msg msg--ai";
  pending.innerHTML = `<p>Reading stored data…</p>`;
  log.appendChild(pending);
  log.scrollTop = log.scrollHeight;

  try {
    const data = await S.ask(clean);
    const checked = data.verified ? " · checked against stored rows" : "";
    pending.innerHTML = `
      <p>${S.esc(data.answer || "No answer.").replace(/\n/g, "<br>")}</p>
      ${askSourcesHtml(data.sources)}
      <p class="tiny" style="margin-top:8px">Stored data only${checked}.</p>`;
  } catch (error) {
    pending.innerHTML = `<p>${S.esc(error.message || "Ask AI could not answer.")}</p>`;
  } finally {
    askBusy = false;
    if (input) {
      input.disabled = false;
      input.focus({ preventScroll: true });
    }
    if (button) {
      button.disabled = false;
      button.textContent = "Send";
    }
    log.scrollTop = log.scrollHeight;
  }
}

// ── events ──────────────────────────────────────────────────────────────────

document.addEventListener("click", (event) => {
  const open = event.target.closest("[data-open]");
  if (open) {
    event.preventDefault();
    openOverlay(open.dataset.open, open);
    return;
  }

  if (event.target.closest("[data-close]")) {
    closeOverlays();
    return;
  }

  const watch = event.target.closest("[data-watch]");
  if (watch) {
    event.preventDefault();
    const key = watch.dataset.watch;
    setWatch(key, !S.isWatched(key));
    return;
  }

  const unwatch = event.target.closest("[data-unwatch]");
  if (unwatch) {
    event.preventDefault();
    setWatch(unwatch.dataset.unwatch, false, unwatch);
    return;
  }

  const removeAlertButton = event.target.closest("[data-remove-rule]");
  if (removeAlertButton) {
    event.preventDefault();
    removeRule(removeAlertButton.dataset.removeRule, removeAlertButton);
    return;
  }

  const addAlertButton = event.target.closest("[data-rule-add]");
  if (addAlertButton) {
    event.preventDefault();
    addRuleFromRow(addAlertButton);
    return;
  }

  const own = event.target.closest("[data-own]");
  if (own) {
    event.preventDefault();
    const key = own.dataset.own;
    toggleOwned(key, own.dataset.owned !== "1", own);
    return;
  }

  const specFind = event.target.closest("[data-spec-find]");
  if (specFind) {
    event.preventDefault();
    specFindCard(specFind.dataset.specFind, specFind);
    return;
  }

  const specUse = event.target.closest("[data-spec-use]");
  if (specUse) {
    event.preventDefault();
    useSpec(specUse.dataset.specUse);
    return;
  }

  const postageSet = event.target.closest("[data-postage-set]");
  if (postageSet) {
    event.preventDefault();
    savePostage(postageSet.dataset.postageSet || "PSA");
    return;
  }

  const backupUpload = event.target.closest("[data-backup-upload]");
  if (backupUpload) {
    event.preventDefault();
    document.getElementById("backup-file")?.click();
    return;
  }

  const chanceSet = event.target.closest("[data-chance-set]");
  if (chanceSet) {
    event.preventDefault();
    const input = document.getElementById("chance-input");
    const typed = String(input?.value || "").trim();
    if (!typed) {
      if (location.hash === "#/collection") render();
      else location.hash = "#/collection";
      return;
    }
    const pct = Math.min(99, Math.max(1, Number(typed)));
    if (location.hash === `#/collection/${pct}`) render();
    else location.hash = `#/collection/${pct}`;
    return;
  }

  const worthDays = event.target.closest("[data-worth-days]");
  if (worthDays) {
    const value = worthDays.dataset.worthDays;
    const target = value === "0" ? "#/grading/any" : `#/grading/${value}`;
    if (location.hash === target) render();
    else location.hash = target;
    return;
  }

  const worthRaw = event.target.closest("[data-worth-raw]");
  if (worthRaw) {
    state.worthMaxRaw = Number(worthRaw.dataset.worthRaw) || 0;
    render();
    return;
  }

  const catFilter = event.target.closest("[data-cat-filter]");
  if (catFilter) {
    // Navigating is the whole update: hashchange re-renders with the new filter and a
    // first page. Setting state and calling render() here let the old hash win, so a
    // chip clicked on a tile's filter snapped back to it.
    const target = V.catalogueFilterHref(catFilter.dataset.catFilter);
    if (location.hash === target) render();
    else location.hash = target;
    return;
  }

  const catPage = event.target.closest("[data-cat-page]");
  if (catPage && !catPage.disabled) {
    state.oppOffset = Math.max(0, state.oppOffset + (catPage.dataset.catPage === "next" ? PAGE : -PAGE));
    render();
    return;
  }

  const collectionFilter = event.target.closest("[data-collection-filter]");
  if (collectionFilter) {
    state.collectionFilter = collectionFilter.dataset.collectionFilter;
    render();
    return;
  }

  const collectionView = event.target.closest("[data-collection-view]");
  if (collectionView) {
    state.collectionView = collectionView.dataset.collectionView === "cards" ? "cards" : "table";
    render();
    return;
  }

  const view = event.target.closest("[data-view]");
  if (view) {
    state.oppView = view.dataset.view;
    render();
    return;
  }

  const rail = event.target.closest("[data-rail]");
  if (rail) {
    const track = document.querySelector(`[data-rail-track="${rail.dataset.rail}"]`);
    const amount = Math.max(260, track?.clientWidth * 0.7 || 400) * Number(rail.dataset.dir);
    track?.scrollBy({ left: amount, behavior: "smooth" });
    return;
  }

  const row = event.target.closest("tr[data-href]");
  if (row) {
    location.hash = row.dataset.href;
    return;
  }

  const ask = event.target.closest("[data-ask]");
  if (ask) {
    askReply(ask.dataset.ask);
    return;
  }

  if (!event.target.closest(".popover") && !event.target.closest("[data-open]")) {
    for (const id of ["pop-alerts", "pop-profile"]) {
      const node = document.getElementById(id);
      if (!node || node.hidden) continue;
      const hadFocus = node.contains(document.activeElement);
      node.hidden = true;
      if (hadFocus) restoreOverlayFocus();
    }
  }
});

document.addEventListener("change", (event) => {
  if (event.target.id === "collection-sort") {
    state.collectionSort = event.target.value;
    render();
  }
  if (event.target.id === "cat-order") {
    state.oppOrder = event.target.value;
    state.oppOffset = 0;
    render();
  }
  if (event.target.id === "backup-file") {
    const input = event.target;
    const file = input.files?.[0];
    if (file) uploadBackupFile(file, input);
  }
  const ruleKind = event.target instanceof Element ? event.target.closest("[data-rule-kind]") : null;
  if (ruleKind) syncRuleField(ruleKind.closest(".watch-row"));
});

document.addEventListener("submit", (event) => {
  if (event.target.id === "ask-form") {
    event.preventDefault();
    const input = document.getElementById("ask-input");
    const value = input.value.trim();
    if (!value) return;
    askReply(value);
    input.value = "";
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Tab" && !event.ctrlKey && !event.metaKey && !event.altKey) {
    const node = overlayNode();
    if (!node) return;
    const scope = node.querySelector(".sheet-panel, .modal-card") || node;
    const items = focusableIn(scope);
    if (!items.length) {
      event.preventDefault();
      focusOverlay(node);
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (!scope.contains(active)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    } else if (event.shiftKey && (active === first || active === scope)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
    return;
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openOverlay("search");
    return;
  }
  // The postage box takes Enter as its Save button does.
  const postageField = event.target instanceof Element
    ? event.target.closest("[data-postage-input]")
    : null;
  if (event.key === "Enter" && postageField) {
    event.preventDefault();
    savePostage(postageField.dataset.postageInput);
    return;
  }
  const ruleField = event.target instanceof Element
    ? event.target.closest("[data-rule-threshold]")
    : null;
  if (event.key === "Enter" && ruleField) {
    event.preventDefault();
    const button = ruleField.closest(".watch-row")?.querySelector("[data-rule-add]");
    if (button) addRuleFromRow(button);
    return;
  }
  if (event.key === "Escape") {
    closeOverlays();
    return;
  }
  if (event.key === "/" && !overlayNode() && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
    event.preventDefault();
    openOverlay("search");
  }
});

document.getElementById("search-input")?.addEventListener("input", (event) => searchInput(event.target.value));

// nav: transparent over the hero, solid once the page moves
const nav = document.getElementById("nav");
const onScroll = () => {
  nav.classList.toggle("is-solid", window.scrollY > 24);
};
window.addEventListener("scroll", onScroll, { passive: true });

window.addEventListener("hashchange", render);

function toast(message) {
  const node = document.getElementById("toast");
  if (!node) return;
  node.textContent = message;
  node.hidden = false;
  requestAnimationFrame(() => node.classList.add("is-on"));
  clearTimeout(node._timer);
  node._timer = setTimeout(() => {
    node.classList.remove("is-on");
    setTimeout(() => { node.hidden = true; }, 250);
  }, 1900);
}

// Artwork is served by TCGdex; a printing with no asset must not leave a broken
// icon in a hero. The box keeps its size and the panel shows its own background.
document.addEventListener("error", (event) => {
  const img = event.target;
  if (img instanceof HTMLImageElement) img.classList.add("is-broken");
}, true);

// ── boot ────────────────────────────────────────────────────────────────────

// Only hide reveal targets once this script is running, so a load failure shows copy
// instead of an empty page.
document.documentElement.classList.add("js-reveal");

onScroll();

async function boot() {
  await Promise.allSettled([S.loadWatchlist(), S.loadAlerts()]);
  updateWatchBadge();
  updateAlertBadge();
  renderAlerts();
  render();
}

boot();
