#!/usr/bin/env python3
"""Validate tron-market pack definitions and optionally inspect upstream releases."""

from __future__ import annotations

import argparse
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
DEFAULT_PACKS_DIR = ROOT / "packs"
DEFAULT_MAX_ENTRIES = 10


def write_json_report(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--packs-dir",
        type=Path,
        default=DEFAULT_PACKS_DIR,
        help="Directory containing <packId>.json files (e.g. extracted PR data).",
    )
    parser.add_argument(
        "--only-list",
        type=Path,
        default=None,
        help="Newline-separated list of filenames inside --packs-dir to verify remotely.",
    )
    parser.add_argument(
        "--verify-remote",
        action="store_true",
        help="Verify all packs in --packs-dir against live GitHub Releases.",
    )
    parser.add_argument(
        "--max-entries",
        type=int,
        default=DEFAULT_MAX_ENTRIES,
        help="Maximum number of entries allowed in --only-list.",
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=None,
        help="Optional path to write structured gate results JSON.",
    )
    args = parser.parse_args()

    try:
        packs = load_all_packs(args.packs_dir)
    except MarketError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        write_json_report(
            args.json,
            {
                "ok": False,
                "checked": 0,
                "tooMany": None,
                "failures": [{"packId": "<static>", "repo": "", "problems": [str(err)]}],
                "verified": [],
                "nativePacks": [],
            },
        )
        return 1

    tier_summary = ", ".join(
        f"{runtime}={sum(1 for p in packs if p['runtime'] == runtime)}"
        for runtime in ("declarative", "wasm", "native")
    )
    print(f"Static validation passed for {len(packs)} pack definition(s) ({tier_summary}).")

    packs_to_verify: list[dict[str, Any]] = []
    if args.only_list is not None:
        raw_names = [
            line.strip()
            for line in args.only_list.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        target_names = set(raw_names)
        if args.max_entries > 0 and len(target_names) > args.max_entries:
            write_json_report(
                args.json,
                {
                    "ok": False,
                    "checked": 0,
                    "tooMany": {"count": len(target_names), "limit": args.max_entries},
                    "failures": [],
                    "verified": [],
                    "nativePacks": [],
                },
            )
            print(
                f"ERROR: Too many pack entries ({len(target_names)} > {args.max_entries}) in one PR.",
                file=sys.stderr,
            )
            return 1
        packs_by_file = {f"{p['packId']}.json": p for p in packs}
        missing = sorted(name for name in target_names if name not in packs_by_file)
        if missing:
            msg = f"Target file(s) missing from validated packs: {', '.join(missing)}"
            write_json_report(
                args.json,
                {
                    "ok": False,
                    "checked": 0,
                    "tooMany": None,
                    "failures": [{"packId": "<missing>", "repo": "", "problems": [msg]}],
                    "verified": [],
                    "nativePacks": [],
                },
            )
            print(f"ERROR: {msg}", file=sys.stderr)
            return 1
        packs_to_verify = [packs_by_file[name] for name in sorted(target_names)]
    elif args.verify_remote:
        packs_to_verify = packs

    if not packs_to_verify:
        write_json_report(
            args.json,
            {
                "ok": True,
                "checked": 0,
                "tooMany": None,
                "failures": [],
                "verified": [],
                "nativePacks": [],
            },
        )
        return 0

    client = GitHubClient()
    failures: list[dict[str, Any]] = []
    verified: list[dict[str, Any]] = []

    for pack in packs_to_verify:
        pack_id = pack["packId"]
        repo = pack["repo"]
        print(f"Verifying upstream repository & releases for {pack_id} ({repo})...")
        problems: list[str] = []
        try:
            if pack["readmeUrl"]:
                client.check_url_exists(pack["readmeUrl"])
            _, releases = collect_pack_releases(
                client,
                pack,
                max_releases=5,
                force_inspect=True,
            )
            if not releases:
                problems.append(
                    f"No valid release .zip matching packId `{pack_id}` found in {repo}"
                )
            else:
                verified.append(
                    {
                        "packId": pack_id,
                        "repo": repo,
                        "releaseCount": len(releases),
                        "latestVersion": releases[0]["version"],
                        "platform": pack["platform"],
                        "runtime": pack["runtime"],
                    }
                )
                print(f"  OK: verified {len(releases)} release(s) for {pack_id}")
        except MarketError as err:
            problems.append(str(err))

        if problems:
            failures.append({"packId": pack_id, "repo": repo, "problems": problems})
            print(f"ERROR ({pack_id}): {'; '.join(problems)}", file=sys.stderr)

    ok = len(failures) == 0
    write_json_report(
        args.json,
        {
            "ok": ok,
            "checked": len(packs_to_verify),
            "tooMany": None,
            "failures": failures,
            "verified": verified,
            "nativePacks": [
                p["packId"] for p in packs_to_verify if p["runtime"] == "native"
            ],
        },
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
