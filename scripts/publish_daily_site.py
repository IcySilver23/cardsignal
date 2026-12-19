"""Build and publish the public site snapshot after the daily scheduler finishes.

This script is safe to run repeatedly (for example every 30 minutes from Task
Scheduler):

1. It checks the database ledger for the daily CardSignal scheduler jobs
   (Cardmarket, TCGCSV live prices, product mapping, bars, signals, forecast
   and buy back-test). It publishes only after all of them finished successfully
   for the latest completed pipeline day, and once per UTC day.
2. It rebuilds the JSON snapshot under ``site/data/`` from the local database
   using ``scripts/build_site_data.py``.
3. It uploads the snapshot as assets on a dated GitHub Release
   (``site-data-YYYYMMDD-HHMMSS``) instead of committing the data to Git, so the
   Git repository does not grow with daily data.
4. It triggers the ``Deploy GitHub Pages`` workflow. That workflow downloads the
   release assets and deploys them with the site, so the live site reads the new
   data.
5. It waits for the deploy, removes old data releases (keeping the newest two),
   and records the published pipeline day in ``data/site_publish.json``.

Usage:
    .venv/Scripts/python.exe scripts/publish_daily_site.py
    .venv/Scripts/python.exe scripts/publish_daily_site.py --force --skip-build
    .venv/Scripts/python.exe scripts/publish_daily_site.py --force --no-dispatch
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DB_PATH = ROOT / "data" / "db" / "cardsignal.db"
OUT_DIR = ROOT / "site" / "data"
LOCK_PATH = ROOT / "data" / "site_publish.lock"
STATE_PATH = ROOT / "data" / "site_publish.json"
LOG_PATH = ROOT / "data" / "logs" / "site_publish.log"

REPO = "IcySilver23/cardsignal"
API = "https://api.github.com"
DATA_PREFIX = "site-data-"
TOP_FILES = (
    "cards.json",
    "showcase.json",
    "movers.json",
    "forecast.json",
    "grading-worth.json",
    *(f"grading-worth-raw-{cap}.json" for cap in (5, 10, 25, 50, 100)),
    "buy.json",
    "meta.json",
)
SHARDS = 128
STUCK_AFTER = timedelta(hours=2)
# Keep child console programs (the snapshot builder, git credential lookup)
# from opening a window when the scheduled task runs under pythonw.exe.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

log = logging.getLogger("cardsignal.publish")


def configure_logging() -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    file_handler.setFormatter(formatter)
    log.handlers.clear()
    log.addHandler(file_handler)
    # pythonw.exe (the Task Scheduler launcher) has no console streams.
    if sys.stdout is not None:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        log.addHandler(stream_handler)


def parse_ts(text: str) -> datetime:
    value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def daily_jobs() -> list[tuple[str, str]]:
    from services.workers.scheduler import _jobs

    return [(job.name, job.schedule_utc) for job in _jobs()]


def latest_success(conn: sqlite3.Connection, job_name: str) -> datetime | None:
    row = conn.execute(
        """SELECT finished_at FROM ingestion_run
            WHERE job_name=? AND status IN ('ok','partial')
              AND finished_at IS NOT NULL
            ORDER BY finished_at DESC LIMIT 1""",
        (job_name,),
    ).fetchone()
    return parse_ts(row["finished_at"]) if row else None


def scheduler_readiness(
    now: datetime,
) -> tuple[date | None, str]:
    """Return the newest completed pipeline day, or None with a reason."""
    if not DB_PATH.exists():
        return None, f"database not found: {DB_PATH}"
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        jobs = daily_jobs()
        names = [name for name, _ in jobs]
        placeholders = ",".join("?" for _ in names)

        busy: list[str] = []
        for row in conn.execute(
            f"""SELECT job_name, started_at FROM ingestion_run
                 WHERE status='running' AND job_name IN ({placeholders})
                 ORDER BY started_at DESC""",
            names,
        ):
            try:
                if now - parse_ts(row["started_at"]) <= STUCK_AFTER:
                    busy.append(row["job_name"])
            except ValueError:
                continue

        last = {name: latest_success(conn, name) for name in names}
        anchor = last.get("derive.buy_backtest")
        if anchor is None:
            return None, "no successful derive.buy_backtest run yet"
        pipeline_day = anchor.astimezone(timezone.utc).date()
        expected_label = "derive.buy_backtest"

        missing: list[str] = []
        for name, hhmm in jobs:
            hour, minute = (int(part) for part in hhmm.split(":"))
            due = datetime(
                pipeline_day.year,
                pipeline_day.month,
                pipeline_day.day,
                hour,
                minute,
                tzinfo=timezone.utc,
            )
            done = last.get(name)
            if done is None or done < due:
                missing.append(f"{name} (needs success after {due.strftime('%H:%M')}Z)")
        if missing:
            return None, "waiting for daily jobs: " + "; ".join(missing)
        if busy:
            return None, "daily job still running: " + ", ".join(sorted(set(busy)))
        return (
            pipeline_day,
            f"all daily jobs finished for {pipeline_day.isoformat()} "
            f"({expected_label} run observed)",
        )
    finally:
        conn.close()


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def acquire_lock() -> bool:
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("ascii"))
            os.close(fd)
            return True
        except FileExistsError:
            try:
                age = time.time() - LOCK_PATH.stat().st_mtime
            except OSError:
                continue
            if age > 3 * 3600:
                try:
                    LOCK_PATH.unlink()
                except OSError:
                    return False
                continue
            return False
    return False


def release_lock() -> None:
    try:
        LOCK_PATH.unlink()
    except OSError:
        pass


def build_snapshot(workers: int) -> None:
    cmd = [
        sys.executable,
        "-u",
        str(ROOT / "scripts" / "build_site_data.py"),
        "--force-shards",
        "--workers",
        str(workers),
    ]
    log.info("building snapshot: %s", " ".join(cmd))
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=CREATE_NO_WINDOW,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            log.info("build: %s", line)
    code = proc.wait()
    if code != 0:
        raise RuntimeError(f"build_site_data.py failed with exit code {code}")


def validate_snapshot() -> list[tuple[str, Path]]:
    entries: list[tuple[str, Path]] = []
    for name in TOP_FILES:
        path = OUT_DIR / name
        if not path.is_file() or path.stat().st_size < 50:
            raise RuntimeError(f"snapshot file missing or empty: {path}")
        entries.append((name, path))
    for index in range(SHARDS):
        path = OUT_DIR / "card" / f"{index:03d}.json"
        if not path.is_file() or path.stat().st_size < 1000:
            raise RuntimeError(f"snapshot shard missing or empty: {path}")
        entries.append((f"card-{index:03d}.json", path))
    cards = json.loads((OUT_DIR / "cards.json").read_text(encoding="utf-8"))
    counts = cards.get("counts") or {}
    log.info(
        "snapshot ready: %d files, %d catalogue cards",
        len(entries),
        int(counts.get("all") or len(cards.get("rows") or [])),
    )
    return entries


def github_token() -> str:
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        return token
    git = shutil.which("git") or "git"
    env = dict(os.environ)
    env["GCM_INTERACTIVE"] = "Never"
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        completed = subprocess.run(
            [git, "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            text=True,
            capture_output=True,
            cwd=ROOT,
            env=env,
            timeout=60,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"could not read GitHub credentials from git: {exc}") from exc
    if completed.returncode != 0:
        raise RuntimeError(
            "no GitHub credentials found; set GITHUB_TOKEN or sign in with Git Credential Manager"
        )
    for line in completed.stdout.splitlines():
        if line.startswith("password="):
            value = line[len("password=") :].strip()
            if value:
                return value
    raise RuntimeError("git credential fill returned no password")


def headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def create_release(token: str, tag: str, generated_at: str) -> dict:
    import requests

    payload = {
        "tag_name": tag,
        "target_commitish": "main",
        "name": f"CardSignal data snapshot {tag.removeprefix(DATA_PREFIX)}",
        "body": (
            f"Site data snapshot generated {generated_at}. "
            "Uploaded automatically by scripts/publish_daily_site.py. "
            "Data assets only; no snapshot files are committed to Git history."
        ),
        "prerelease": True,
        "make_latest": "false",
    }
    response = requests.post(
        f"{API}/repos/{REPO}/releases",
        headers=headers(token),
        json=payload,
        timeout=60,
    )
    if response.status_code != 201:
        raise RuntimeError(
            f"create release failed: HTTP {response.status_code} {response.text[:300]}"
        )
    release = response.json()
    log.info("created release %s (%s)", tag, release.get("html_url"))
    return release


def delete_release(token: str, release_id: int, tag: str) -> None:
    import requests

    try:
        requests.delete(
            f"{API}/repos/{REPO}/releases/{release_id}",
            headers=headers(token),
            timeout=60,
        )
        requests.delete(
            f"{API}/repos/{REPO}/git/refs/tags/{tag}",
            headers=headers(token),
            timeout=60,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("could not delete incomplete release %s: %s", tag, exc)


def upload_asset(release: dict, asset_name: str, path: Path, token: str) -> dict:
    import requests

    base_url = str(release["upload_url"]).split("{")[0]
    url = f"{base_url}?name={asset_name}"
    data = path.read_bytes()
    last_error = ""
    for attempt in range(1, 4):
        try:
            response = requests.post(
                url,
                headers={
                    **headers(token),
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(data)),
                },
                data=data,
                timeout=300,
            )
            if response.status_code in (201, 202):
                return response.json()
            last_error = f"HTTP {response.status_code} {response.text[:200]}"
            if response.status_code not in (429, 500, 502, 503, 504):
                break
        except requests.RequestException as exc:
            last_error = str(exc)
        time.sleep(2**attempt)
    raise RuntimeError(f"upload {asset_name} failed: {last_error}")


def upload_snapshot(
    token: str, release: dict, entries: list[tuple[str, Path]], workers: int
) -> None:
    log.info("uploading %d snapshot assets to %s", len(entries), release["tag_name"])
    total_bytes = sum(path.stat().st_size for _, path in entries)
    done = 0
    uploaded_bytes = 0
    started = time.time()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(upload_asset, release, name, path, token): (name, path)
            for name, path in entries
        }
        for future in as_completed(futures):
            name, path = futures[future]
            future.result()
            done += 1
            uploaded_bytes += path.stat().st_size
            if done == len(entries) or done % 10 == 0:
                elapsed = max(time.time() - started, 0.001)
                log.info(
                    "uploaded %d/%d (%.1f/%.1f MB, %.1f MB/s)",
                    done,
                    len(entries),
                    uploaded_bytes / 1_000_000,
                    total_bytes / 1_000_000,
                    uploaded_bytes / 1_000_000 / elapsed,
                )


def dispatch_pages(token: str, tag: str, generated_at: str) -> datetime:
    import requests

    dispatched_at = datetime.now(timezone.utc)
    response = requests.post(
        f"{API}/repos/{REPO}/dispatches",
        headers=headers(token),
        json={
            "event_type": "site-data",
            "client_payload": {"tag": tag, "generated_at": generated_at},
        },
        timeout=60,
    )
    if response.status_code != 204:
        raise RuntimeError(
            f"repository dispatch failed: HTTP {response.status_code} {response.text[:300]}"
        )
    log.info("triggered Deploy GitHub Pages for %s", tag)
    return dispatched_at


def wait_for_deploy(token: str, dispatched_at: datetime, timeout: int) -> dict:
    import requests

    deadline = time.time() + timeout
    last_status = ""
    while time.time() < deadline:
        response = requests.get(
            f"{API}/repos/{REPO}/actions/runs",
            headers=headers(token),
            params={"event": "repository_dispatch", "per_page": 20},
            timeout=60,
        )
        if response.status_code == 200:
            runs = [
                run
                for run in response.json().get("workflow_runs", [])
                if run.get("name") == "Deploy GitHub Pages"
            ]
            fresh = []
            for run in runs:
                try:
                    created = parse_ts(run.get("created_at") or "")
                except ValueError:
                    continue
                if created >= dispatched_at - timedelta(seconds=20):
                    fresh.append(run)
            if fresh:
                run = max(fresh, key=lambda item: item.get("created_at") or "")
                status = str(run.get("status") or "")
                if status == "completed":
                    if run.get("conclusion") == "success":
                        log.info("Pages deploy succeeded: %s", run.get("html_url"))
                        return run
                    raise RuntimeError(
                        f"Pages deploy failed ({run.get('conclusion')}): {run.get('html_url')}"
                    )
                if status != last_status:
                    last_status = status
                    log.info("Pages deploy %s: %s", status, run.get("html_url"))
        time.sleep(10)
    raise RuntimeError(f"timed out after {timeout}s waiting for the Pages deploy")


def prune_releases(token: str, keep: int) -> None:
    import requests

    try:
        response = requests.get(
            f"{API}/repos/{REPO}/releases",
            headers=headers(token),
            params={"per_page": 100},
            timeout=60,
        )
        response.raise_for_status()
        data_releases = [
            release
            for release in response.json()
            if str(release.get("tag_name", "")).startswith(DATA_PREFIX)
            and not release.get("draft")
        ]
        data_releases.sort(key=lambda release: release.get("created_at") or "", reverse=True)
        for release in data_releases[keep:]:
            tag = str(release["tag_name"])
            deleted = requests.delete(
                f"{API}/repos/{REPO}/releases/{release['id']}",
                headers=headers(token),
                timeout=60,
            )
            if deleted.status_code not in (204, 404):
                log.warning("could not delete old release %s: HTTP %s", tag, deleted.status_code)
            tag_deleted = requests.delete(
                f"{API}/repos/{REPO}/git/refs/tags/{tag}",
                headers=headers(token),
                timeout=60,
            )
            if tag_deleted.status_code not in (204, 404, 422):
                log.warning("could not delete old tag %s: HTTP %s", tag, tag_deleted.status_code)
            log.info("pruned old data release %s", tag)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not prune old data releases: %s", exc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="publish even if the daily jobs are not due or already published")
    parser.add_argument("--skip-build", action="store_true", help="upload the existing site/data files without rebuilding")
    parser.add_argument("--test-build", action="store_true", help="rebuild and validate only; upload nothing")
    parser.add_argument("--no-dispatch", action="store_true", help="upload the release but do not trigger or wait for Pages deploy")
    parser.add_argument("--no-wait", action="store_true", help="trigger Pages deploy and exit without waiting for it")
    parser.add_argument("--workers", type=int, default=max(1, min(8, os.cpu_count() or 1)))
    parser.add_argument("--upload-workers", type=int, default=4)
    parser.add_argument("--keep-releases", type=int, default=2)
    parser.add_argument("--wait-seconds", type=int, default=1200)
    parser.add_argument("--check-auth", action="store_true", help="check saved GitHub credentials and exit")
    args = parser.parse_args(argv)

    configure_logging()
    if args.check_auth:
        try:
            import requests

            token = github_token()
            response = requests.get(
                f"{API}/repos/{REPO}",
                headers=headers(token),
                timeout=60,
            )
            if response.status_code != 200:
                raise RuntimeError(f"GitHub auth check returned HTTP {response.status_code}")
            permissions = response.json().get("permissions") or {}
            if not permissions.get("push"):
                raise RuntimeError("GitHub credential has no push permission for this repo")
            log.info("GitHub auth OK for %s (push permission present)", REPO)
            return 0
        except Exception as exc:  # noqa: BLE001
            log.error("GitHub auth check failed: %s", exc)
            return 1
    if not acquire_lock():
        log.info("another publish is already running; exiting")
        return 0
    try:
        now = datetime.now(timezone.utc)
        try:
            ready_day, reason = scheduler_readiness(now)
        except Exception as exc:  # noqa: BLE001
            if not args.force:
                raise RuntimeError(f"could not check scheduler state: {exc}") from exc
            ready_day, reason = None, f"could not check scheduler state: {exc}"
        log.info("scheduler readiness: %s", reason)

        if not args.force:
            if ready_day is None:
                log.info("daily snapshot not due yet; exiting")
                return 0
            state = load_state()
            if state.get("published_for_utc") == ready_day.isoformat():
                log.info("already published for %s (%s); exiting", ready_day, state.get("tag"))
                return 0

        if not args.skip_build:
            build_snapshot(args.workers)
        entries = validate_snapshot()
        if args.test_build:
            log.info("test build complete; nothing uploaded")
            return 0

        token = github_token()
        if args.no_dispatch and not args.force:
            raise RuntimeError("--no-dispatch requires --force")

        generated_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        tag = f"{DATA_PREFIX}{now.strftime('%Y%m%d-%H%M%S')}"
        release = create_release(token, tag, generated_at)
        try:
            upload_snapshot(token, release, entries, args.upload_workers)
        except Exception:
            delete_release(token, int(release["id"]), tag)
            raise

        run = None
        if not args.no_dispatch:
            dispatched_at = dispatch_pages(token, tag, generated_at)
            if not args.no_wait:
                run = wait_for_deploy(token, dispatched_at, args.wait_seconds)

        if not args.no_dispatch:
            prune_releases(token, max(1, args.keep_releases))

        state = {
            "published_for_utc": ready_day.isoformat() if ready_day else None,
            "tag": tag,
            "generated_at": generated_at,
            "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "workflow_run": run.get("html_url") if run else None,
        }
        save_state(state)
        log.info("publish complete: %s", json.dumps(state))
        return 0
    except Exception as exc:  # noqa: BLE001
        log.exception("publish failed: %s", exc)
        return 1
    finally:
        release_lock()


if __name__ == "__main__":
    raise SystemExit(main())
