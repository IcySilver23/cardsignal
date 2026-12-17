# CardSignal

CardSignal is a local Pokémon TCG research tool. It runs on your computer and keeps its data in a local database. It has no accounts, no cloud sync, and no telemetry.

## Public site

Open the GitHub Pages site: https://icysilver23.github.io/cardsignal/

The public site is the CardSignal interface reading a real snapshot of the local database. It includes the full 32,243-card catalogue, observed prices and signals, chart history, grading ladders, grade value rankings, the buy list and the 90-day forecast. Ask AI is not on the public site.

My cards, watchlist, alert rules and postage stay in the browser's `localStorage`. My cards can download and restore a JSON backup file. No account or server is needed.

Grading plans use built-in current fee schedules for PSA, CGC, BGS, SGC and TAG, and start with an automatic postage estimate, so adding a card needs no fee or postage setup. A postage figure you save in the browser still overrides the estimate. ACE prices in GBP and is not part of the USD ladder.

Snapshot data is not committed to Git history. It is uploaded as assets on dated `site-data-*` GitHub Releases. The `Deploy GitHub Pages` workflow downloads the newest data release into `site/data/` during deployment, so daily updates add no commits and do not grow the repository. Only the newest two data releases are kept.

The snapshot is rebuilt from the local database with:

```bash
.venv/Scripts/python.exe scripts/build_site_data.py
```

That command reads `data/db/cardsignal.db` in read-only mode and writes `site/data/` (ignored by Git). To preview `site/` locally without building data, serve the folder over HTTP; when `site/data/` is missing, the page reads the newest public snapshot from `https://icysilver23.github.io/cardsignal/data/`. To build and publish it to GitHub by hand:

```bash
.venv/Scripts/python.exe scripts/publish_daily_site.py --force
```

### Daily automatic update

`scripts/publish_daily_site.py` runs from Windows Task Scheduler every 30 minutes (task `CardSignal-PublishSite`, registered by `scripts/register_tasks.ps1`). It waits until the daily scheduler jobs in `ingestion_run` have finished successfully (Cardmarket, TCGCSV live prices, product mapping, bars, signals, forecast and buy back-test), rebuilds `site/data/`, uploads a `site-data-*` release, triggers the Pages deploy, and prunes old data releases. It publishes once per UTC day and catches up after the PC was off.

To register or refresh both Windows tasks:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/register_tasks.ps1
```

Publishing needs network access and the GitHub credential saved for this PC (the same one `git push` uses), or a `GITHUB_TOKEN` environment variable. The publisher logs to `data/logs/site_publish.log`.

## What it does

- Browse a Pokémon card catalogue and daily price history.
- See prices and guides from TCGdex, TCGplayer (through TCGCSV), Cardmarket, PriceCharting, and CompsAPI.
- Estimate grading costs and compare raw and graded values.
- Track the cards you own in **My cards**, with a grade-or-sell plan.
- Watch cards and set price or movement alerts.
- View a simple rise-or-sink forecast and back-tests.
- Ask questions about cards, prices, your collection, watchlist, alerts, backups, and the site. Ask AI uses a local Ollama model and refuses numbers that are not in stored rows.

## Data and privacy

- The app listens only on `127.0.0.1`. It has no sign-in, so do not expose it to a network or the public internet as is.
- No data, logs, or secrets are in this repository. `.gitignore` excludes `data/`, logs, keys, `.env` files, and local screenshots.
- Do not commit or publish your local database, price exports, backups, logs, or API keys.
- Some price sources allow local research use only. Check each source's terms before you share any data. See `config/sources.toml` and `docs/DATA_SOURCE_FEASIBILITY.md`.
- The license covers this project's code and docs. It does not cover third-party data, card images, or trademarks.

## Requirements

- Windows. The helper scripts and paths use Windows formats.
- Python 3. The project was tested on Python 3.13.
- Network access for data imports.
- Optional: [Bun](https://bun.sh/) for the JavaScript test.
- Optional: [Ollama](https://ollama.com/) for Ask AI.

## Setup

Run these commands from the project folder in Git Bash:

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
```

If Git Bash says `python: command not found`, create the virtual environment with the full path to your Python. For example:

```bash
"/c/Users/$USERNAME/AppData/Local/Programs/Python/Python313/python.exe" -m venv .venv
```

`requirements.txt` installs the packages the site needs to run. `requirements-dev.txt` adds the test tools.

Create the database:

```bash
.venv/Scripts/python.exe scripts/init_db.py
```

## Run the site

Import a small catalogue first, then start the server:

```bash
.venv/Scripts/python.exe scripts/import_tcgdex.py --limit 2
.venv/Scripts/python.exe scripts/serve_api.py --port 8010
```

Open `http://127.0.0.1:8010/ui/`.

- For the full catalogue, run `.venv/Scripts/python.exe scripts/import_tcgdex.py` without `--limit`. It resumes if stopped and takes a long time.
- Price captures and derived data run through the scheduler: `.venv/Scripts/python.exe -m services.workers.scheduler --once`.
- To run the scheduler every hour, register the Windows task with `powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/register_tasks.ps1`.

## Optional: Ask AI

Ask AI needs Ollama running at `http://127.0.0.1:11434` with the model `llama3.2:3b`:

```bash
ollama pull llama3.2:3b
```

The rest of the site works without Ask AI.

## Configuration

Environment variables:

| Name | Default | Use |
|---|---|---|
| `CARDSIGNAL_DB` | `data/db/cardsignal.db` | Database file |
| `CARDSIGNAL_COLLECTION_BACKUP` | `data/backups/collection.json` | Automatic My cards backup |
| `CARDSIGNAL_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama address |
| `CARDSIGNAL_OLLAMA_MODEL` | `llama3.2:3b` | Ollama model |
| `CARDSIGNAL_OLLAMA_TIMEOUT` | `90` | Ask AI timeout in seconds |
| `COMPSAPI_KEY` | none | Optional key for graded sold prices |

- Get a free `COMPSAPI_KEY` from CompsAPI if you want graded sold prices.
- `data/compsapi.key` is also read for this key, but it is ignored by Git. Never commit it.
- `PSA_API_TOKEN` and `YOUTUBE_API_KEY` appear in `config/sources.toml`; those sources are off by default.

## Tests

```bash
.venv/Scripts/python.exe -m pytest -q
bun test tests/test_watchlist_migration.test.mjs
```

The Python test command needs `requirements-dev.txt`. The Bun test is optional.

## Project layout

- `site/` — static GitHub Pages site (real app UI; `site/data/` is built locally or downloaded from the latest GitHub Release during deployment).
- `services/api/` — FastAPI app and the local web page (`static/`).
- `services/workers/` — data imports, price bars, forecasts, and scheduler.
- `packages/` — shared database, config, adapters, indicators, and grading logic.
- `scripts/` — setup, import, backfill, and run scripts.
- `migrations/` — SQLite schema migrations.
- `config/` — source registry and score weights.
- `tests/` — Python and Bun tests.
- `docs/` — design notes and progress log.
- `.github/workflows/` — tests and GitHub Pages deployment.

## License

MIT. See `LICENSE`.

This tool is for research. It is not financial advice.
