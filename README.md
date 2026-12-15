# CardSignal

CardSignal is a local Pokémon TCG research tool. It runs on your computer and keeps its data in a local database. It has no accounts, no cloud sync, and no telemetry.

## Public demo

Open the GitHub Pages demo: https://icysilver23.github.io/cardsignal/

The demo is a static showcase with made-up sample cards, prices and charts. It does not connect to your local database, live price feeds, backups or Ask AI. No scraped market data is published there.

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

- `site/` — static GitHub Pages demo with sample data.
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
