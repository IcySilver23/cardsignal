"""Download the latest CardSignal data snapshot from GitHub Releases.

The public site's data is published as release assets named ``cards.json`` and
``card-000.json`` ... ``card-127.json``. This script downloads one snapshot
release and places the files under ``site/data/`` (with the card shards in
``site/data/card/``) so the Pages workflow can deploy them together with the UI.
No snapshot data is committed to the Git history.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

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


def _headers(token: str | None) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "CardSignal-release-fetch",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def api_json(url: str, token: str | None) -> dict:
    request = urllib.request.Request(url, headers=_headers(token))
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def resolve_release(repo: str, tag: str, token: str | None) -> dict:
    if tag:
        url = f"{API}/repos/{repo}/releases/tags/{urllib.parse.quote(tag, safe='')}"
        return api_json(url, token)
    releases = api_json(f"{API}/repos/{repo}/releases?per_page=100", token)
    data = [
        release
        for release in releases
        if str(release.get("tag_name", "")).startswith(DATA_PREFIX)
        and not release.get("draft")
    ]
    if not data:
        raise SystemExit("no site-data-* release found; publish a snapshot first")
    data.sort(key=lambda release: release.get("created_at") or "", reverse=True)
    return data[0]


def download_asset(url: str, dest: Path, expected_size: int | None) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    request = urllib.request.Request(
        url, headers={"User-Agent": "CardSignal-release-fetch"}
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            with tmp.open("wb") as handle:
                shutil.copyfileobj(response, handle, length=1024 * 1024)
        size = tmp.stat().st_size
        if expected_size is not None and size != int(expected_size):
            raise RuntimeError(
                f"{dest.name}: downloaded {size} bytes, expected {expected_size}"
            )
        tmp.replace(dest)
        return size
    finally:
        if tmp.exists():
            tmp.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="IcySilver23/cardsignal")
    parser.add_argument("--tag", default="", help="release tag; omit for newest site-data-* release")
    parser.add_argument("--out", default="site/data", help="output directory")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    tag = (args.tag or "").strip()
    release = resolve_release(args.repo, tag, token)
    tag = str(release["tag_name"])
    assets = {
        asset["name"]: asset
        for asset in release.get("assets", [])
        if asset.get("state", "uploaded") == "uploaded"
    }

    expected: list[tuple[str, Path]] = []
    out_dir = Path(args.out)
    for name in TOP_FILES:
        if name not in assets:
            raise SystemExit(f"release {tag} is missing asset {name}")
        expected.append((name, out_dir / name))
    for index in range(SHARDS):
        asset_name = f"card-{index:03d}.json"
        if asset_name not in assets:
            raise SystemExit(f"release {tag} is missing asset {asset_name}")
        expected.append((asset_name, out_dir / "card" / f"{index:03d}.json"))

    total_bytes = 0
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {}
        for asset_name, dest in expected:
            asset = assets[asset_name]
            futures[
                pool.submit(
                    download_asset,
                    str(asset["browser_download_url"]),
                    dest,
                    asset.get("size"),
                )
            ] = asset_name
        for future in as_completed(futures):
            name = futures[future]
            try:
                total_bytes += future.result()
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{name}: {exc}")

    if failures:
        raise SystemExit("download failed:\n  " + "\n  ".join(failures))
    created = release.get("created_at") or ""
    try:
        when = datetime.fromisoformat(created.replace("Z", "+00:00")).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
    except ValueError:
        when = created
    print(
        f"Downloaded {len(expected)} files ({total_bytes / (1024 * 1024):.1f} MB) "
        f"from release {tag} ({when}) into {out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
