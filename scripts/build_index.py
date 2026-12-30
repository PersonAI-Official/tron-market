#!/usr/bin/env python3
"""Aggregate packs/*.json + GitHub Releases into root index.json (Schema v1)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from market_lib import (
    GitHubClient,
    MarketError,
    collect_pack_releases,
    load_all_packs,
)

ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = ROOT / "packs"
CATEGORIES_FILE = ROOT / "categories.json"
INDEX_FILE = ROOT / "index.json"


def load_existing_index() -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, dict[str, Any]]]:
    if not INDEX_FILE.is_file():
        return {}, {}
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, {}
    if not isinstance(data, dict) or data.get("schemaVersion") != 1:
        return {}, {}
    existing_releases: dict[tuple[str, str], dict[str, Any]] = {}
    existing_packs: dict[str, dict[str, Any]] = {}
    for pack in data.get("packs") or []:
        if not isinstance(pack, dict) or not isinstance(pack.get("packId"), str):
            continue
        pack_id = pack["packId"]
        existing_packs[pack_id] = pack
        for rel in pack.get("releases") or []:
            if isinstance(rel, dict) and isinstance(rel.get("version"), str):
                existing_releases[(pack_id, rel["version"])] = rel
    return existing_releases, existing_packs


def load_base_categories() -> list[str]:
    if not CATEGORIES_FILE.is_file():
        return []
    data = json.loads(CATEGORIES_FILE.read_text(encoding="utf-8"))
    return [c.strip() for c in data if isinstance(c, str) and c.strip()]


def main() -> int:
    packs = load_all_packs(PACKS_DIR)
    existing_releases, existing_packs = load_existing_index()
    categories = load_base_categories()
    client = GitHubClient()

    built_packs: list[dict[str, Any]] = []
    errors: list[str] = []

    for pack in packs:
        pack_id = pack["packId"]
        for pack_category in pack["categories"]:
            if pack_category not in categories:
                categories.append(pack_category)

        try:
            repo_meta, releases = collect_pack_releases(
                client,
                pack,
                existing_releases=existing_releases,
            )
            if not releases:
                raise MarketError("no valid release archives found")
            description = pack["description"] or str(repo_meta.get("description") or "").strip()
            stars = repo_meta.get("stargazers_count")
            built_packs.append(
                {
                    "packId": pack_id,
                    "name": pack["name"],
                    "description": description,
                    "repo": pack["repo"],
                    "source": pack["source"],
                    "category": pack["category"],
                    "categories": pack["categories"],
                    "author": pack["author"],
                    "stars": stars,
                    "readmeUrl": pack["readmeUrl"],
                    "platform": pack["platform"],
                    "runtime": pack["runtime"],
                    "platformScope": pack["platformScope"],
                    "platforms": pack["platforms"],
                    "releases": releases,
                }
            )
            print(f"Indexed {pack_id}: {len(releases)} release(s), stars={stars}")
        except MarketError as err:
            errors.append(f"{pack_id}: {err}")
            print(f"WARN: failed to refresh {pack_id}: {err}", file=sys.stderr)
            if pack_id in existing_packs:
                built_packs.append(existing_packs[pack_id])

    previous_comparable: dict[str, Any] | None = None
    if INDEX_FILE.is_file():
        try:
            prev = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
            if isinstance(prev, dict):
                previous_comparable = {
                    "schemaVersion": prev.get("schemaVersion"),
                    "categories": prev.get("categories"),
                    "packs": prev.get("packs"),
                }
        except (OSError, json.JSONDecodeError):
            previous_comparable = None

    next_comparable = {
        "schemaVersion": 1,
        "categories": categories,
        "packs": built_packs,
    }
    if previous_comparable == next_comparable:
        print("index.json content is unchanged; skipping write.")
        return 0

    output = {
        "schemaVersion": 1,
        "generatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "categories": categories,
        "packs": built_packs,
    }
    INDEX_FILE.write_text(
        json.dumps(output, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {INDEX_FILE} with {len(built_packs)} pack(s).")
    if errors and not built_packs:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
