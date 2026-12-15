# UI Design Guide — CardSignal AI

Design specification for the web client (`apps/web`). Route map and component locations are defined in `SYSTEM_ARCHITECTURE.md §6`; this document fixes the values.

**Visual references are behavioural, not decorative:** TradingView for chart interaction, Koyfin for panel density and multi-market tables, Finviz for heatmap encoding, LunarCrush for social-attention tables, Bloomberg for information-per-pixel, Collectr's single-card screen for the mobile card-show layout. No logo, wordmark, icon set, screenshot, layout file or font file from any of them is used. Every visual decision below is specified in our own terms.

---

## 1. Design principles

| # | Principle | Consequence in the UI |
|---|---|---|
| P1 | **Information per pixel is the product.** Screen space is the scarce resource, not attention. | 28–32px rows, 13px base, 4px spacing scale, no 24px page margins, no 80px hero blocks. |
| P2 | **Colour is a measurement, never a mood.** | Only four semantic hues (analytical blue, positive green, negative red, warn amber) plus a neutral scale. No gradient fills, no glows, no tinted card backgrounds for decoration. |
| P3 | **Every number is traceable.** | A price, score or forecast never renders alone; its source, timestamp and staleness render adjacent or in the tooltip. |
| P4 | **Absence is information.** | Missing data renders as an em dash with a reason, never as `0`, never as a plausible-looking gap in a line. |
| P5 | **Density degrades, it does not collapse.** | At narrow widths columns drop and labels shorten; the table never becomes a stack of cards. |
| P6 | **Motion only explains state change.** | 120–160ms on hover/focus/expand. No entrance animations, no pulsing, no parallax. |
| P7 | **One accent per panel.** | A panel may have at most one element in the analytical-blue accent (the active control or the primary metric). Everything else is neutral. |
| P8 | **The honest state outranks the pretty state.** | If confidence is low, the score is visually demoted even when it is 90. If the source is stale, the value is dimmed even when it is the headline number. |

### 1.1 Density philosophy

A trader's terminal is read in saccades: the eye lands on change, not on structure. Therefore:

- **Rows carry the alignment load:** numbers right-aligned, tabular figures, unit in the header not in the cell.
- **Hierarchy by weight and colour, not by size.** Three text sizes only (11/12, 13, 15); a metric label and its value share a row rather than stacking.
- **Whitespace is used to separate groups, not to pad boxes.** 12px between panels, 8px between groups inside a panel, 4px between related rows.
- **No empty card exists.** A panel with no data renders its explicit empty state at the same height as its populated state, so the grid does not reflow.

---

## 2. Design tokens

### 2.1 Colour — dark theme (only theme in v1)

| Token | Hex | Use |
|---|---|---|
| `bg-base` | `#0b0d10` | App background, behind everything |
| `bg-panel` | `#12151a` | Panel and card surfaces |
| `bg-elevated` | `#171b21` | Popovers, dropdowns, drawers, sticky headers |
| `bg-hover` | `#1c2128` | Row hover, control hover |
| `bg-active` | `#222833` | Selected row, pressed control, active tab |
| `border-subtle` | `#1f242c` | Default 1px hairline between rows/panels |
| `border-strong` | `#2b323c` | Panel edges, focused input outline base |
| `text-primary` | `#e6e9ef` | Values, headings |
| `text-secondary` | `#9aa4b2` | Labels, units, secondary metadata |
| `text-tertiary` | `#6b7480` | Timestamps, disabled, placeholder |
| `accent-blue` | `#4c8dff` | Analytical indicators, links, active control, selected tab underline |
| `accent-blue-dim` | `#1e3358` | Blue fills at 20% (bands, selection background) |
| `positive` | `#2fbf71` | Gains, bullish stance, healthy source |
| `positive-dim` | `#173627` | Positive row tint (max one per table) |
| `negative` | `#e5484d` | Losses, bearish stance, failing source |
| `negative-dim` | `#3a1c1f` | Negative row tint |
| `warn` | `#d99a2b` | Stale data, degraded source, incomplete evidence, low confidence |
| `warn-dim` | `#3a2c12` | Warning banner background |
| `neutral-100` | `#78828f` | Neutral stance, hold, unchanged values |
| `overlay-scrim` | `rgba(6,8,11,0.72)` | Modal/drawer backdrop |

Semantic mapping is fixed: **blue = analysis/coverage/forecast**, **green = up/bullish/healthy**, **red = down/bearish/failing**, **amber = caution/uncertainty/staleness**. No other hue is introduced. Category colours for heatmap sectors (sets, Pokémon types, illustrators) come from a 10-step desaturated ramp derived from these tokens at fixed opacity — never from a rainbow palette.

**Accessibility (mandatory):** the green/red pair is not distinguishable for deuteranopia/protanopia (~8% of males) and must never be the sole carrier of meaning.

1. Every signed value renders with an explicit sign (`+3.4%`, `-1.2%`).
2. Every directional badge pairs colour with a glyph (`▲` / `▼`) and the word where space allows.
3. Heatmap tiles carry a numeric label inside the tile at ≥44px width; below that, the label is available on hover/focus and the tile keeps its sign in text.
4. Contrast: body text `#e6e9ef` on `#12151a` = 13.9:1; secondary `#9aa4b2` on panel = 7.1:1; tertiary `#6b7480` on panel = 4.4:1 (allowed for 12px+ non-essential metadata only). `positive` and `negative` are never used for text below 12px, and never as the only text colour for a value that also appears in a table — the value itself stays `text-primary`; the colour is applied to the change column.

### 2.2 Typography

Font: **Inter** (variable, self-hosted woff2, no CDN). Fallback stack: `Inter, "Segoe UI", system-ui, sans-serif`. Monospace for identifiers only: `ui-monospace, "Cascadia Mono", Consolas, monospace`.

| Token | Size / line-height | Weight | Use |
|---|---|---|---|
| `text-micro` | 11 / 14 | 500 | Table headers, units, chip labels, axis ticks |
| `text-table` | 12 / 16 | 400 (500 for the name column) | Table cells, dense lists |
| `text-base` | 13 / 18 | 400 | Body copy, form labels, panel subtitles |
| `text-metric` | 15 / 20 | 600 | Panel headline numbers |
| `text-metric-lg` | 20 / 24 | 600 | Page-level numbers (dashboard totals, card price) |
| `text-title` | 15 / 20 | 600 | Page and panel titles |
| `text-h1` | 18 / 24 | 600 | Route title, used once per page |

Numbers always use `font-feature-settings: "tnum" 1, "cv05" 1, "ss01" 1; font-variant-numeric: tabular-nums;` so digits do not shift as values update. Letter-spacing: `-0.01em` on metric sizes, `0.02em` uppercase on `text-micro` table headers.

### 2.3 Spacing, radius, borders, elevation, motion

| Token | Value | Note |
|---|---|---|
| `space-1`…`space-8` | 4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 px | Only these eight values are permitted |
| `radius-sm` | 4px | Buttons, inputs, chips, badges |
| `radius-md` | 6px | Panels, cards, popovers, drawers |
| `radius-pill` | 999px | Status pills only (nothing else is rounded) |
| Border | `1px solid var(--border-subtle)` | All panel edges and row dividers; never 2px except focus |
| Shadow | none on panels | `0 8px 24px rgba(0,0,0,.45)` for popovers/menus/drawers only; `0 0 0 1px var(--accent-blue)` for focus rings |
| Motion | `120ms ease-out` hover/press, `160ms ease-out` expand/collapse/drawer | `prefers-reduced-motion: reduce` ⇒ 0ms. No animation of numeric values (counters, odometers, chart draw-in). |
| Density mode | `comfortable` (32px rows) / `compact` (28px rows) | Global setting in `/settings`, stored per user |

No box-shadow on cards, no gradient fills except the forecast band and treemap tiles, no glow, no backdrop-blur except the command palette scrim.

---

## 3. Layout system

### 3.1 Shell

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ TOPBAR 72px: [≡] CardSignal   [⌘K search…]      ● Market: OPEN  ● Data 4h  🔔  [Analyst] │
├──────────────┬───────────────────────────────────────────┬──────────────────┤
│ SIDEBAR      │ MAIN WORKSPACE (scrolls)                  │ ANALYST PANEL    │
│ 56 / 220px   │ route content                             │ 360–560px, resiz.│
│              │                                           │ [collapse ›]     │
└──────────────┴───────────────────────────────────────────┴──────────────────┘
```

| Region | Spec |
|---|---|
| Sidebar collapsed | 56px, icon-only, tooltip on hover with 400ms delay, 6px icon-label gap removed |
| Sidebar expanded | 220px, section labels in `text-micro` uppercase `text-tertiary`, 28px rows, 2px active bar in `accent-blue` on the left edge of the active item |
| Sidebar sections | Overview / Research / Intelligence / Grading / Portfolio / AI & System (exactly the brief's groups), collapsible per section, state persisted |
| Topbar height | 48px, sticky, `bg-panel`, 1px bottom border |
| Topbar contents | (1) sidebar toggle, (2) 12px wordmark text, (3) global search input 280–420px with `⌘K` hint, (4) market status pill (see §4.11), (5) data-freshness pill, (6) notifications bell with unread count, (7) analyst panel toggle |
| Main workspace | max-width none; 12px padding at ≥1440, 8px below; panels in a 12-column grid with 12px gutters |
| Analyst panel | resizable 360–560px, default 400px, drag handle 4px, double-click resets; collapsed state is a 40px rail with a single expand button |
| Scroll | independent scroll per column; the topbar and page header never scroll away inside a panel |

**Persistence keys** (Zustand + `localStorage`, versioned and namespaced `csai.v1.*`):

| Key | Value |
|---|---|
| `csai.v1.layout.sidebar` | `{collapsed: boolean}` |
| `csai.v1.layout.analyst` | `{width: number, collapsed: boolean}` |
| `csai.v1.layout.dashboard` | `{widgets: [{id, x, y, w, h, visible}]}` |
| `csai.v1.layout.table.<tableId>` | `{columns: [{key, visible, width}], sort: {key, dir}, density: 'comfortable'\|'compact'}` |
| `csai.v1.filters.<route>` | last filter set per scanner/screener |
| `csai.v1.chart.<panelId>` | `{range, overlays: string[], source: 'tcgplayer'\|'cardmarket'}` |
| `csai.v1.theme` | `{density, reducedMotion}` |

### 3.2 Breakpoints (desktop-first; mobile is a single route)

| Width | Behaviour |
|---|---|
| ≥1600 | Sidebar expanded by default, analyst panel open, 4-up dashboard widgets, all table columns |
| 1440–1599 | Full layout, 3-up widgets |
| 1280–1439 | Sidebar collapsed to 56px by default, analyst panel collapsed to rail, table drops 2 lowest-priority columns (secondary marketplace, listing count) |
| 1024–1279 | Analyst panel becomes an overlay drawer (400px from the right, scrim), tables drop to essential columns, charts lose side legend |
| 768–1023 | Sidebar becomes an overlay drawer, topbar search collapses to an icon that opens the palette, card page tabs scroll horizontally with edge fade |
| <768 | Only `/show` (card-show mode) and `/research/cards/[key]` overview are supported; everything else shows a "desktop workspace" notice with a link to card-show mode |
| 480 (card-show) | Single column, 16px page padding, 44px minimum tap targets, price and verdict above the fold, no sidebar, no analyst panel |

---

## 4. Component inventory

### 4.1 Data table (`components/tables/DataTable`)

| Aspect | Spec |
|---|---|
| Row height | 32px comfortable / 28px compact; header 30px sticky, `bg-elevated`, 1px bottom border |
| Text | `text-table`; name column `text-primary` weight 500, truncates with ellipsis and full value on hover |
| Numeric columns | Right-aligned, tabular-nums, unit in the header (`Price (USD)`), never repeated per cell |
| Columns | User-configurable via a columns popover (checkboxes + drag order + width drag on header edge); persisted per table id |
| Sort | Click header cycles asc/desc/none; sort arrow 8px, `accent-blue` when active; sort is server-side for >500 rows |
| Sparkline | 64×18px, 1.5px stroke, `positive`/`negative` by period change, no axis, no fill |
| Staleness dot | 6px circle before the first cell: green ≤2d, amber 3–13d, red ≥14d, hollow ring = no data. Tooltip: `Last observation 2026-12-04 · 3d ago · source TCGCSV` |
| Row expand | Chevron in a 24px leading column; expands to a 120px detail strip (provenance, observation counts, score breakdown, source links) inside the table, not a modal |
| Selection | Click selects (single), `⌘/Ctrl`-click multi; selection bar appears above the header with bulk actions |
| States | `loading` = 8 skeleton rows at exact row height; `empty` = the shared empty state (§4.13); `error` = inline error row spanning the table with retry; `stale` = header shows the freshness chip |
| Density | Toggle in the table toolbar, persisted |

### 4.2 Score badge

Two cells, never merged: `OPP 72` and a confidence indicator.

| Variant | Render |
|---|---|
| Normal | `bg-elevated`, 1px border, number in `text-primary` 12px 600, `text-micro` label `OPP` in `text-tertiary` |
| High score, weak evidence (opportunity ≥70 and confidence <0.45) | Number rendered in `warn`, label becomes `OPP?`, and the row gains a right-edge 2px `warn` bar. Tooltip: `Score 82 with confidence 0.31 — evidence is thin. This is not a buy signal.` |
| Insufficient | Renders as `—` with `text-tertiary` and tooltip naming the minimum data requirement |
| Correlated components | A small `ⓘ` beside the badge when `correlated_pairs` is non-empty; tooltip lists which weights overlap and the effective cap |

### 4.3 Confidence meter

Horizontal 40×4px track, `bg-elevated`; fill in `accent-blue` for ≥0.7, `warn` for 0.4–0.69, `neutral-100` below 0.4. Numeric value always shown as `0.62` beside the track (never a bare bar). Tooltip itemises the four inputs: observations, staleness, source agreement, interval width — each with its contribution.

### 4.4 Risk chip

Pill, 20px height, 10px horizontal padding: `Low` (`positive` text on `positive-dim`), `Med` (`warn`/`warn-dim`), `High` (`negative`/`negative-dim`), `Unknown` (`neutral-100` on `bg-elevated`). Always accompanied by the numeric risk score in the tooltip and by the top risk factor's name in the expanded row.

### 4.5 Recommendation pill

Closed set from `PROJECT_SPECIFICATION.md §5.1`. Neutral framing: pills use `bg-elevated` with a 1px border and coloured text, never a filled saturated background (that would read as a call to action). `insufficient_data` renders muted with a dashed border. Every pill is a link to the evidence drawer.

### 4.6 Attribution line (`components/ui/SourceLine`)

Always rendered with any third-party datum:

```
TCGCSV · aggregate market · observed 2026-12-06 20:05 UTC · 1d ago · USD
```

- `text-micro`, `text-tertiary`; source name is a link when a canonical URL exists.
- If the source's `permitted_use` requires attribution, `attribution_text` from the source row renders verbatim.
- If `data_mode='imported'`, the line gains `· imported from CSV`; if `demo`, it gains a `DEMO` chip.

### 4.7 Freshness indicator

Pill in the topbar and at the top of every market-data panel:

| Condition | Render |
|---|---|
| All enabled sources ran within their cadence | `Data 4h` with green dot |
| One source late but within 2× cadence | `Data 26h` amber dot, tooltip lists the late source |
| Any source failed its last run | `Data stale` red dot, tooltip with last error and a link to `/system/sources` |
| No ingestion has ever run | `No data` grey pill, links to the bootstrap script |

### 4.8 Chart panel header

`[Title · set/number]  [7d|30d|90d|180d|1y|3y|All]  [Source ▾]  [Indicators ▾]  [⤢]`

Segmented control 24px tall, active segment `bg-active` with `text-primary`; the range control is the only place blue is used in the header. `Indicators ▾` is a checkbox list (SMA 20/50/200, EMA 21, Bollinger, RSI pane, volume pane disabled with reason). Overlay choices persist per panel id.

### 4.9 Tooltip / crosshair

- Crosshair: 1px `#3a424e` dashed vertical + horizontal, price label on the right axis in `bg-elevated` with 1px border, time label on the bottom axis.
- Tooltip is a fixed-width 220px panel, 8px from the cursor, flipping side near the viewport edge; rows: `date`, `value + source`, `Δ vs previous observation`, `staleness`, and any active overlay values.
- Tooltip content comes from the series payload; it never recomputes a statistic.
- Keyboard: `←/→` move the crosshair by one observation, `Esc` dismisses; the same tooltip renders for keyboard focus (accessibility parity).

### 4.10 Status pills (market + sources)

`Market: OPEN` / `CLOSED` / `THIN` — derived from our own observation recency (e.g. `THIN` when <20% of tracked products have an observation in 7 days), not from an exchange calendar that does not exist for this asset class. Tooltip states the derivation.

### 4.11 Empty state

Centered in the panel, max 320px wide: 20px line icon (only permitted decorative use), `text-base` `text-secondary` one-line statement of *why* it is empty, then one action. Example: `No price observations yet. The first TCGCSV capture is scheduled for 20:30 UTC.` Actions are text buttons, not filled blocks.

### 4.12 Loading and error

- **Skeleton:** exact row/panel dimensions, `bg-elevated` blocks at 40% opacity, no shimmer animation (a static skeleton at the true size prevents layout shift and does not fake progress).
- **Error:** bordered panel, `negative` left bar 2px, message, `run_id` in monospace micro text, `Retry` and `View logs` actions. Never a modal, never a full-page takeover for a single failed widget.

### 4.13 Insufficient-data card

The most-used state in this product, so it is designed first:

```
┌───────────────────────────────────────────────────────────┐
│ INSUFFICIENT DATA                              [warn bar] │
│ Forecast unavailable for this card.                        │
│ Needs ≥40 observations over ≥90 days; has 11 over 14 days. │
│ Closest available: 30-day trend from 11 observations. →    │
└───────────────────────────────────────────────────────────┘
```

`bg-panel`, 1px `border-strong`, 2px `warn` left bar, `text-base` for the statement, `text-secondary` for the requirement, one link to the nearest honest alternative. It is never styled as an error and never offers a "try anyway" button.

### 4.14 Demo-data banner

When `data_mode='demo'` anywhere on screen: a 28px full-width bar under the topbar, `warn-dim` background, `warn` text `DEMO DATA — not real market prices. Switch to live in Settings.` plus a link. Individual values also carry the `DEMO` chip. The banner cannot be dismissed while demo data is displayed.

---

## 5. Charting surface

Library split: `lightweight-charts` for price series (fast, canvas, native crosshair); Apache ECharts for heatmap, distribution/histogram, scatter (comparables), and treemap. Both are themed from the tokens above; no library default colours survive.

### 5.1 Price series rendering

| Element | Spec |
|---|---|
| Price line | 1.5px `#e6e9ef` (or per-source colour when comparing: USD `#e6e9ef`, EUR `#8b93a7`) |
| Interpolated segments | Where `daily_bar.is_interpolated=1`, drawn as a 1.5px **dashed** line in `text-tertiary`, with a legend note `dashed = no observation that day` |
| Observation markers | 3px dots on actual observations only, in `accent-blue`, hidden below 200 observations to avoid clutter |
| Forecast | `p50` line in `accent-blue` 1.5px dashed; band `p10–p90` filled `accent-blue` at 12% opacity, band edges 1px `accent-blue-dim`; band begins at the last real observation with a 1px vertical `text-tertiary` divider labelled `forecast` |
| Event markers | 8px diamonds on the top axis: news `warn`, social `accent-blue`, creator `#a78bfa` (the single permitted extra hue, reserved for creator events), prediction `text-secondary`. Click opens a popover with title, timestamp, source link |
| Support/resistance | Horizontal 1px dashed `text-tertiary` at detected levels, labelled on the right axis; max 4 levels; toggleable |
| Overlays | SMA lines 1px, 40% opacity, distinguishable by dash pattern not by colour alone (solid 20, dashed 50, dotted 200) |
| Axes | Left: price with currency; right: `%` change from range start when the range control is set to `%` mode; time axis adaptive (days → `04 Dec`, months → `Dec 26`, years → `2026`) |
| Volume pane | **Absent.** No free source gives units. The pane slot shows `Volume unavailable — no source reports units.` when the user opens it |

**Candlesticks are disabled.** The chart toolbar's candle icon renders disabled with the tooltip: `Candlesticks need transaction-level OHLC. Available data is a daily aggregate, so a candle would be an invented shape. Enable an eBay CSV import to unlock.` The rule is enforced in the chart component (`candlesEnabled = nSales > 0 && hasIntradayDispersion`), not just in copy.

### 5.2 Chart interaction

Zoom via wheel/trackpad and drag-to-select; pan by drag after select; double-click resets; range buttons snap to the presets. All presets are calendar ranges (7/30/90/180/365/all), and the component requests exactly that window from the API — no client-side slicing of a larger payload.

---

## 6. Page-level specifications

### 6.1 Dashboard (`/`)

```
┌ header: "Market overview" · date · freshness pill · [Customise] ┐
├ 12-col grid, 12px gutters, widgets 3/4/6/12 cols wide ──────────┤
│ [Market index   4] [Portfolio value 4] [Sentiment 4]            │
│ [Top opportunities 6]      [Top grading 6]                      │
│ [Biggest gainers 4] [Biggest decliners 4] [Unusual activity 4]   │
│ [AI briefing 8]                    [Catalysts 4]                │
│ [Watchlist 6]  [Creator recs 6]                                 │
│ [Source health 12]                                              │
└─────────────────────────────────────────────────────────────────┘
```

12 widgets: market index, portfolio value, market sentiment, top opportunities, top grading opportunities, emerging social trends, biggest increases, biggest decreases, latest creator recommendations, upcoming catalysts, watchlist performance, AI daily briefing, data-source health (13 with unusual activity). Draggable/resizable via a grid library with the layout in `csai.v1.layout.dashboard`; each widget has a 24px header with a drag handle, `⋯` menu (Hide / Expand / Settings) and no decorative icon. Widgets render their own empty/insufficient states at fixed height.

### 6.2 Card research page (`/research/cards/[key]`)

```
┌ [image 96px] Kanji Name · set · number · rarity · illustrator  [variant ▾] [☆ watch] │
│ PRICE  $142.10  +3.4% 30d      OPP 72  CONF 0.62  RISK Med   [insufficient?]        │
│ attribution line · freshness · [View evidence]                                       │
├ tabs: Overview | Technical | Price history | Listings | Forecast | Social |          │
│       News & catalysts | Grading | Comparables | Prediction history                  │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

| Tab | Contents |
|---|---|
| Overview | Price chart (90d default), key stats grid, opportunity breakdown with applied weights, top 3 supporting and top 3 contradicting evidence lines, risks, recommendation pill |
| Technical | Indicator table (value, signal, min-obs satisfied), trend strength, support/resistance list with distance %, pattern list with confidence and the window it was detected in |
| Price history | Full-range chart, observation table (date, source, kind, value, Δ), data-quality notes, source coverage bar |
| Listings | Active-listing depth from `listing_snapshot`, lowest/median ask, sellers where available; explicitly labelled `asking prices, not sales` |
| Forecast | Horizon table (7/30/90/180/365) with p10/p50/p90, P(up), expected return, abstention per horizon, model id and `reevaluate_by` |
| Social | Mention timeline, video/post table with stance chips and context quotes, mention-count chart with the "independent items only" note |
| News & catalysts | Linked news list with confirmed/rumour markers, catalyst timeline, impact rationale per item |
| Grading | Raw vs graded table, economics calculator preloaded with this card's prices, population and growth, condition-analysis entry point |
| Comparables | 8–12 similar cards (same set, same illustrator, same era, same rarity) with scores; selection method stated |
| Prediction history | Every historical prediction for this card: generated_at, horizon, p50, realised, error, within-band flag; append-only and never edited |

### 6.3 Opportunity Scanner (`/research/scanner`)

```
┌ [scanner ▾ 14 options] [filters rail 240px] │ results table (dense)        │
│ Budget max        [   ]                      │ OPP  Card        Price  30d │
│ Card price min/max[   ][   ]                 │ 82   Furret...  $12.40 +18% │
│ Set ▾  Pokémon ▾  Rarity ▾  Language ▾       │ ...                          │
│ Risk max [   ]  Confidence min [   ]         │                              │
│ Expected return min [   ]                    │ [evidence drawer 420px →]   │
│ Holding period ▾  Volume/sales ▾             │                              │
└──────────────────────────────────────────────┴──────────────────────────────┘
```

Filter rail is sticky, 240px, every control 28px tall with a label above in `text-micro`; active filter count appears on a `Clear` button. Each row opens the evidence drawer (right, 420px, overlay on <1280): the score breakdown with applied weights, the scanner's match reasons, the underlying observations, and the risk factors. "No results" states which filter removed the last row.

### 6.4 Market heatmap (`/market/heatmap`)

ECharts treemap. **Sizing** = one chosen metric (market-index weight / observation count / portfolio value), stated in the header, log-scaled with a clamp so one vintage card cannot dominate. **Colour** = 30-day change on a diverging scale centred at 0 (`negative` −30% → neutral → `positive` +30%, clamped, with `warn` for insufficient data). Grouping control: by set / era / rarity / illustrator / Pokémon type. Tile label: short name + `+x.x%`; below 44×28px the tile is a bare colour block whose tooltip carries the data. Legend is a horizontal gradient bar with 5 tick labels. Clicking a tile navigates to the card page.

### 6.5 Creator Tracker (`/intel/creators`)

Table: creator, platform, predictions, evaluated, directional accuracy with **interval** (`0.61 [0.52–0.69]`), excess vs market, sample-size tier chip, last prediction date, follow toggle. Sortable; default sort is lower-bound of the accuracy interval, not the point estimate. The row expands to show the shrunk-accuracy explanation and the checkpoint breakdown (7/30/90/180/365d). Following a creator adds a filter chip to the dashboard's creator widget.

### 6.6 News / Catalyst calendar (`/intel/news`, `/intel/catalysts`)

Two-column: filterable list (left, 60%) and a month grid calendar (right, 40%). Calendar cells hold 6px event ticks coloured by `confidence` (`confirmed` solid, `likely` 60% opacity, `rumor` dashed border). Every event opens a panel with source URL, publication date, the affected cards computed by the impact job, and a `rumor`/`confirmed` label that is never inferred from tone.

### 6.7 Grading calculator (`/grading/calculator`)

```
┌ inputs (left 380px)            │ outputs (right)                     │
│ Card [search]                  │ Expected net profit   $31.20        │
│ Raw price / source / date      │ Expected ROI          24.6%         │
│ Company + tier ▾ (fee, ETA)    │ Break-even grade      PSA 9         │
│ Shipping both ways, insurance  │ Break-even purchase   $96.40        │
│ Selling fee % (default 13.25%) │ Probability of profit 0.58 [0.44–0.71]│
│ Expected grade probs (editable)│ ── sensitivity table ──             │
│ Turnaround days                │ grade 8 / 9 / 10 rows × price−10%…+10%│
└────────────────────────────────┴─────────────────────────────────────┘
```

Grade probabilities are **user-editable** and default to *empty*, not to a convenient distribution. When empty, expected profit renders as a range across the grades the user has entered values for, and the panel states `Enter grade probabilities or use population context — we do not infer them.` The sensitivity table is the primary output, because a single expected value hides the variance that decides the decision.

### 6.8 Collection / Portfolio (`/portfolio`, `/portfolio/analytics`)

Holdings table (card, kind raw/graded/sealed, qty, cost basis, current value, unrealised, % of portfolio, liquidity chip). Analytics: allocation bars (by set / Pokémon / grade / raw-vs-graded) as horizontal 100% stacked bars with direct labels — not pie charts. Performance: portfolio value line with cost-basis step line, and realised/unrealised split shown as two numbers, never netted into one. Every valuation cell carries its per-item freshness; the portfolio total shows `valued at 06:00 UTC, 9 items stale`.

### 6.9 Model performance (`/models`)

Per model version: status chip (champion/candidate/retired), MASE and CRPS **against the naive baseline as a ratio**, directional accuracy with calibration plot (predicted vs observed in 10 bins), interval coverage 80/95, and a fold-by-fold table. A model with no out-of-sample folds shows `Not yet evaluated` and cannot be promoted. Backtest page adds walk-forward fold visualisation and the after-cost simulated return.

### 6.10 System health (`/system/health`, `/system/sources`)

Source table: source, basis, last run, status, rows in/out/rejected, last error, next scheduled run, `Run now` button. Below: job queue with durations, and the data-quality ledger grouped by reason with counts. This page is where a user answers "why is that number missing?" — every other page's empty state links here with the relevant filter applied.

---

## 7. Data-honesty UI patterns

| Situation | Treatment |
|---|---|
| Stale price (>14d) | Value rendered at `text-secondary` (not `text-primary`), staleness dot red, attribution line prefixed `STALE ·`, and the value's tooltip repeats the age. Never hidden, never silently replaced |
| Moderately stale (3–13d) | Value normal colour, amber dot, `3d ago` in the attribution line |
| Forecast abstained for a horizon | Cell shows `—` with tooltip `Abstained: needs ≥40 observations; has 11.` The horizon row stays visible so absence is legible |
| Forecast present but low confidence (<0.4) | Band drawn at 8% opacity, p50 line `text-tertiary`, and a `LOW CONFIDENCE` chip inside the panel header |
| No volume data | Volume pane and any "volume" column are absent by default; the toggle shows the explanatory line rather than a zero-filled chart |
| Coverage-renormalised score | Badge tooltip reads `Weights renormalised: social unavailable (15%) redistributed. Effective: technical 29%, supply 24%, …` and the score breakdown lists only applied components with their effective weights |
| Low-confidence score | Score demoted per §4.2 (`OPP?` + amber + edge bar); it cannot be sorted into a "buy" list without the confidence filter being acknowledged |
| Demo data | Banner + per-value chip (§4.14); export and share actions disabled while demo is active |
| Imported (CSV) data | Attribution line says `imported`; imported sales are visually distinguished from aggregates in the observation table by a leading `CSV` chip |
| Recommendation surfaces | Mandatory footer, always visible without scrolling inside the report panel: `Research output, not investment advice. Estimates are uncertain; card markets are illiquid and prices are aggregates, not quotes. Verify current prices before transacting. No return is guaranteed.` |
| Population gem rate | Wherever shown: `Population gem rate = share of submitted cards. Submitters pre-screen, so this is not the chance a random raw card gems.` |

---

## 8. Numbers, tables and the metrics glossary

### 8.1 Formatting rules (implemented once in `lib/format.ts`, used everywhere)

| Kind | Rule | Example |
|---|---|---|
| Currency | Symbol + 2dp under $1,000; 0dp with thousands separators at/above; currency code shown in the column header, not per cell | `$142.10`, `$1,284`, header `Price (USD)` |
| Percent | 1dp + explicit sign, `%` immediately after | `+3.4%`, `-0.8%` |
| Compact | 1dp + K/M only in space-constrained cells (market cap style), never for prices | `1.2K`, `3.4M` |
| Signed change | Two columns where space allows: value, then change with sign and colour | `142.10` `+3.4%` |
| Missing | Em dash `—` in `text-tertiary`, tooltip explaining why. **Never `0`, never `N/A` mixed with `—`** | `—` |
| Zero (real) | `0.00` — distinct from missing, and rare in this domain by design | `0.00` |
| Ratios/probabilities | 2dp, no `%` for probabilities (`0.62`), `%` for rates (`61.4%`) — a probability is not a percentage claim | `0.62`, `61.4%` |
| Score | Integer 0–100, no decimals | `72` |
| Dates | `04 Dec 2026` in UI; ISO in tooltips and exports; relative (`3d ago`) only alongside the absolute date in a tooltip | `04 Dec 2026` |
| Percentile/rank | `P72` with the universe size in the tooltip (`of 8,214 cards`) | `P72` |
| Counts | Thousands separators, no compacting in tables | `12,481` |

### 8.2 Metrics glossary (tooltip copy is this table's definition, verbatim)

| Metric | Definition | Formula | Caveat shown in the tooltip |
|---|---|---|---|
| Market price | The marketplace's own aggregate for a printing | source field `aggregate_market` | Not a quote; aggregate of asking prices weighted by recent sales |
| Low | Cheapest current listing aggregate | source `aggregate_low` | Condition semantics differ by source (TCGplayer NM vs Cardmarket EX+) |
| Trend | Cardmarket's trend value | source `aggregate_trend` | EUR; smoothing method is Cardmarket's, not ours |
| 7/30/90d change | Change in aggregate vs the value ~n days earlier | `(p_t / p_{t-n}) - 1` | Uses the nearest available observation, not the exact day; staleness shown |
| Realised volatility | Annualised SD of daily log returns | `std(ln(p_t/p_{t-1})) * sqrt(365)` | Overstates for illiquid cards; requires ≥30 observations |
| Max drawdown | Largest peak-to-trough decline in the window | `min(p_t / cummax(p) - 1)` | Window-dependent; meaningless with sparse data |
| Staleness | Days since the last observation | `today - max(observed_date)` | The single most important caveat on this page |
| Observation count | Number of price observations in the window | `count(*)` | Not sales; aggregates count as observations |
| Liquidity score | 0–100 from observation frequency, dispersion and listing depth | weighted blend, documented in `TECHNICAL_ANALYSIS_DESIGN.md` | A proxy; no source gives true sale volume |
| Opportunity score | Weighted 0–100 blend of seven components | `Σ w_i * s_i / Σ w_i` over available components | Not a probability; correlated components capped |
| Confidence | 0–1 evidence quality | f(observations, staleness, source agreement, interval width) | Not accuracy; a property of the evidence |
| Risk score | 0–100, higher worse | weighted downside factors | Independent of opportunity by design |
| P(up) | Modelled probability the price is higher at the horizon | model output | Calibration shown on `/models`; check it before trusting it |
| Break-even grade | Lowest grade at which grading is profitable | solve `net(grade) = 0` | Depends on the fee, shipping and sale-fee assumptions shown beside it |
| Population | Cards graded at that grade per the grader's report | pop snapshot | Population gem rate is a submitted-sample statistic |
| Mention count | Independent social items mentioning the card | dedup by author + content hash | Not reach; not sentiment |
| Excess vs market | Creator return minus the market index over the same window | `r_card - r_index` | Index composition matters; shown on the index page |

---

## 9. Empty and edge cases (mandated treatments)

| # | Situation | Exact UI treatment |
|---|---|---|
| 1 | New card, 3 observations over 6 days | Chart shows the 3 points as dots with a 1px connecting line (no smoothing); all indicators show `—`; forecast tab shows the insufficient-data card naming the ≥40-obs / ≥90-day requirement; score shows `OPP —` with `insufficient_data` pill |
| 2 | Japanese promo with no prices | Price header shows `—` and `No price source covers this printing`; card metadata, illustrator and comparables still render; a `Add manual price` action is offered |
| 3 | Card with Cardmarket data only | Chart draws EUR series with `EUR` in the axis and a `no USD source` chip; score components renormalised and labelled; currency conversion is **not** applied implicitly |
| 4 | All sources down | Global `Data stale` pill; every price cell dimmed with its last known date; dashboard shows a single top banner listing failed sources with `Run now` links; no zeros anywhere |
| 5 | Demo mode active | Full-width demo banner, per-value `DEMO` chips, export/share disabled, `Switch to live` action |
| 6 | Forecast abstained | Per-horizon `—` plus the abstention reason; the panel header reads `Forecast unavailable`; no band is drawn |
| 7 | No social access (Reddit pending, X unavailable) | Social tab renders an availability table: source, status (`not approved` / `no free access` / `ok`), what it would add. Social component excluded from scoring, with renormalisation stated |
| 8 | Card image missing | 96×134 placeholder with the card name set in `text-secondary`; no broken-image icon, no stock illustration |
| 9 | Index with 12% coverage | Index value renders with a `12% coverage` chip in `warn`; the series is drawn dashed; the index page explains which constituents are missing and why; the index is excluded from comparables and model features |
| 10 | Grading data absent | Grading tab shows `No graded prices for this card — graded values require an eBay CSV import or a graded-price source.` Calculator opens with the raw side filled and the graded side empty, refusing to compute |

---

## 10. Anti-patterns (what would make this look like a template)

| # | Anti-pattern | Fix |
|---|---|---|
| 1 | Giant KPI cards with a label, a number and a sparkline floating in 200px of padding | 28px stat rows: label left, value right, change beside it, sparkline last, 40px total |
| 2 | Rounded 12–16px cards with drop shadows on every surface | 4–6px radii, 1px hairlines, shadow only on overlays |
| 3 | Gradient/glow accents, especially behind numbers or chart areas | Flat fills; the only gradient is the treemap's diverging scale and the forecast band's 12% fill |
| 4 | Rainbow categorical palettes for sets/sectors | Desaturated ramp derived from the four semantic hues at fixed opacity, with direct labels |
| 5 | Decorative iconography (trophy, rocket, crystal ball) next to features | Icons only for controls and status; a line icon may appear in an empty state, nowhere else |
| 6 | Fabricated "market cap", "24h volume", "holders", "sentiment 87%" style stats that no source supports | Only computed metrics appear, each with its formula in the tooltip; volume is absent until a source provides units |
| 7 | Skeleton shimmer, animated counters, chart draw-in animations | Static skeletons, instant values, no entrance motion |
| 8 | A "Buy" / "Sell" call-to-action button, or AI copy written in confident forecast language | Recommendation pills are neutral links to evidence; the analyst writes "signal", "evidence", "risk", never "guaranteed" or "will" |

Additional traps specific to this product: a green/red-only heatmap (add labels and signs); a "0.00" where data is missing (em dash); a pie chart for allocation (100% stacked bars with direct labels); a modal for every row detail (inline expansion or a side drawer, so the table stays visible); tooltips that hide the metric definition only on hover (the glossary is also reachable from `/settings` and the `?` affordance in every table header).
