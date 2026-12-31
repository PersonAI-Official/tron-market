#!/usr/bin/env python3
"""Shared validation, GitHub Release lookup, and ZIP manifest inspection for tron-market."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

MAX_PACK_ZIP_BYTES = 128 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PACK_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RESERVED_OFFICIAL_PREFIXES = ("tron.", "framework.")
OFFICIAL_ORGS = {"personai-official"}
VALID_SOURCES = {"official", "third_party"}
VALID_PLATFORM_SCOPES = {"universal", "platform_specific"}
VALID_OS = {"macos", "windows", "linux", "wsl"}
VALID_RUNTIMES = {"declarative", "wasm", "native"}
PLATFORM_ANY = "any"
ARCH_RE = re.compile(r"^[a-z0-9_]+$")
NATIVE_BINARY_SUFFIXES = (".exe", ".dylib", ".so", ".dll")
MACH_O_MAGICS = {
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"\xca\xfe\xba\xbf",
}
USER_AGENT = "Tron-Market-Registry/1.0"


class MarketError(Exception):
    """Validation or upstream GitHub inspection failure."""


def detect_native_binary(head: bytes) -> str | None:
    """Return the native executable format named by a file header, if any."""
    if head[:4] == b"\x7fELF":
        return "ELF"
    if head[:4] in MACH_O_MAGICS:
        return "Mach-O"
    if len(head) >= 0x40 and head[:2] == b"MZ":
        pe_offset = int.from_bytes(head[0x3C:0x40], "little")
        if pe_offset + 4 <= len(head) and head[pe_offset : pe_offset + 4] == b"PE\0\0":
            return "PE"
    return None


def derive_platform_metadata(platform: str) -> tuple[str, list[dict[str, str]]]:
    """Derive the compatibility projection (`platformScope`, `platforms`) from a
    first-class `platform` value (`any` or `<os>-<arch>`)."""
    if platform == PLATFORM_ANY:
        return "universal", []
    os_name, sep, arch = platform.partition("-")
    if not sep or os_name not in VALID_OS or not ARCH_RE.match(arch):
        raise MarketError(
            f"`platform` must be `any` or `<os>-<arch>` (for example `macos-aarch64`), got `{platform}`"
        )
    # WSL runs Linux binaries, so its compatibility platformKey is `{arch}-linux`.
    runtime_os = "linux" if os_name == "wsl" else os_name
    return "platform_specific", [
        {"os": os_name, "arch": arch, "platformKey": f"{arch}-{runtime_os}"}
    ]


def is_safe_relative_path(path: Any) -> bool:
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        return False
    if ":" in path or "\x00" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


class GitHubClient:
    """Minimal GitHub REST + download client with per-run response caching."""

    def __init__(self, token: str | None = None) -> None:
        self.token = (token or os.environ.get("GITHUB_TOKEN") or "").strip() or None
        self._repo_cache: dict[str, dict[str, Any]] = {}
        self._releases_cache: dict[str, list[dict[str, Any]]] = {}
        self._sums_cache: dict[str, dict[str, str]] = {}
        self._zip_cache: dict[str, dict[str, Any]] = {}

    def _headers(self, accept: str) -> dict[str, str]:
        headers = {
            "Accept": accept,
            "User-Agent": USER_AGENT,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def fetch_bytes(self, url: str, accept: str, max_bytes: int, use_auth: bool = True) -> bytes:
        headers = {"Accept": accept, "User-Agent": USER_AGENT}
        if use_auth and self.token and url.startswith("https://api.github.com/"):
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                content_len = resp.headers.get("Content-Length")
                if content_len and int(content_len) > max_bytes:
                    raise MarketError(f"{url} exceeds size limit ({content_len} > {max_bytes})")
                buf = bytearray()
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    if len(buf) + len(chunk) > max_bytes:
                        raise MarketError(f"{url} exceeds size limit ({max_bytes} bytes)")
                    buf.extend(chunk)
                return bytes(buf)
        except urllib.error.HTTPError as err:
            detail = err.read(512).decode("utf-8", errors="replace").strip()
            raise MarketError(f"HTTP {err.code} fetching {url}: {detail}") from err
        except urllib.error.URLError as err:
            raise MarketError(f"Network error fetching {url}: {err.reason}") from err

    def fetch_json(self, url: str) -> Any:
        raw = self.fetch_bytes(
            url,
            accept="application/vnd.github+json",
            max_bytes=16 * 1024 * 1024,
            use_auth=True,
        )
        return json.loads(raw.decode("utf-8"))

    def get_repo(self, repo: str) -> dict[str, Any]:
        key = repo.lower()
        if key not in self._repo_cache:
            self._repo_cache[key] = self.fetch_json(f"https://api.github.com/repos/{repo}")
        return self._repo_cache[key]

    def get_releases(self, repo: str) -> list[dict[str, Any]]:
        key = repo.lower()
        if key not in self._releases_cache:
            items = self.fetch_json(f"https://api.github.com/repos/{repo}/releases?per_page=30")
            if not isinstance(items, list):
                raise MarketError(f"Unexpected releases payload for {repo}")
            self._releases_cache[key] = [
                rel for rel in items if isinstance(rel, dict) and not rel.get("draft", False)
            ]
        return self._releases_cache[key]

    def get_sha256_sums(self, url: str) -> dict[str, str]:
        if url not in self._sums_cache:
            raw = self.fetch_bytes(url, accept="text/plain", max_bytes=512 * 1024, use_auth=False)
            sums: dict[str, str] = {}
            for line in raw.decode("utf-8", errors="replace").splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) != 2:
                    continue
                digest = parts[0].strip().lower()
                name = parts[1].strip().lstrip("*").removeprefix("./")
                if HEX_SHA256_RE.match(digest) and name:
                    sums[name] = digest
                    sums[Path(name).name] = digest
            self._sums_cache[url] = sums
        return self._sums_cache[url]

    def inspect_zip(self, url: str) -> dict[str, Any]:
        if url in self._zip_cache:
            return self._zip_cache[url]
        data = self.fetch_bytes(
            url,
            accept="application/octet-stream",
            max_bytes=MAX_PACK_ZIP_BYTES,
            use_auth=False,
        )
        if len(data) < 4 or data[:2] != b"PK":
            raise MarketError(f"Asset {url} is not a valid ZIP archive")
        sha256 = hashlib.sha256(data).hexdigest()
        file_size = len(data)
        file_names: list[str] = []
        native_files: list[str] = []
        wasm_headers: dict[str, str] = {}
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "manifest.json" not in zf.namelist():
                    raise MarketError(f"ZIP {url} is missing root manifest.json")
                file_names = sorted(
                    entry.filename for entry in zf.infolist() if not entry.is_dir()
                )
                with zf.open("manifest.json") as mf:
                    manifest_bytes = mf.read(MAX_MANIFEST_BYTES + 1)
                    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                        raise MarketError(f"manifest.json in {url} exceeds {MAX_MANIFEST_BYTES} bytes")
                manifest = json.loads(manifest_bytes.decode("utf-8"))
                signing_key_id = None
                if "signature.json" in zf.namelist():
                    with zf.open("signature.json") as sf:
                        sig = json.loads(sf.read(64 * 1024).decode("utf-8"))
                        if isinstance(sig, dict) and isinstance(sig.get("key_id"), str):
                            signing_key_id = sig["key_id"]
                # Tier gate: `platform: "any"` archives must never smuggle a native
                # executable, regardless of its path or file extension. Scan every
                # entry's leading bytes for Mach-O / ELF / PE magic in addition to
                # the conventional native-library/environment suffixes.
                for name in file_names:
                    if name == "manifest.json":
                        continue
                    lower_name = name.lower()
                    if lower_name.endswith(NATIVE_BINARY_SUFFIXES):
                        native_files.append(name)
                        continue
                    with zf.open(name) as entry:
                        head = entry.read(4096)
                    if lower_name.endswith(".wasm"):
                        wasm_headers[name] = head[:4].hex()
                    if detect_native_binary(head):
                        native_files.append(name)
        except zipfile.BadZipFile as err:
            raise MarketError(f"Corrupt ZIP archive {url}: {err}") from err
        info = {
            "sha256": sha256,
            "fileSize": file_size,
            "manifest": manifest,
            "signingKeyId": signing_key_id,
            "fileNames": file_names,
            "nativeFiles": sorted(set(native_files)),
            "wasmHeaders": wasm_headers,
        }
        self._zip_cache[url] = info
        return info

    def check_url_exists(self, url: str) -> None:
        self.fetch_bytes(url, accept="text/plain, text/markdown", max_bytes=1024 * 1024, use_auth=False)


def validate_pack_id(pack_id: Any) -> str:
    if not isinstance(pack_id, str) or not pack_id:
        raise MarketError("packId must be a non-empty string")
    if pack_id.startswith(".") or len(pack_id) > 128 or not PACK_ID_RE.match(pack_id):
        raise MarketError(f"Invalid packId `{pack_id}`")
    if pack_id == "tron.harness":
        raise MarketError(f"packId `{pack_id}` collides with a built-in Tron pack")
    return pack_id


def validate_pack_definition(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise MarketError(f"{path}: invalid JSON: {err}") from err
    if not isinstance(raw, dict):
        raise MarketError(f"{path}: pack definition must be a JSON object")

    pack_id = validate_pack_id(raw.get("packId"))
    if path.name != f"{pack_id}.json":
        raise MarketError(f"{path}: filename must be `{pack_id}.json`")

    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise MarketError(f"{path}: `name` must be a non-empty string")

    description = raw.get("description")
    if not isinstance(description, dict):
        raise MarketError(
            f"{path}: `description` must be an object with non-empty `zh-CN` and `en` strings"
        )
    description_zh = description.get("zh-CN")
    description_en = description.get("en")
    if not isinstance(description_zh, str) or not description_zh.strip():
        raise MarketError(f"{path}: `description.zh-CN` must be a non-empty string")
    if not isinstance(description_en, str) or not description_en.strip():
        raise MarketError(f"{path}: `description.en` must be a non-empty string")
    description_i18n = {
        "zh-CN": description_zh.strip(),
        "en": description_en.strip(),
    }

    repo = raw.get("repo")
    if not isinstance(repo, str) or not REPO_RE.match(repo):
        raise MarketError(f"{path}: `repo` must match `owner/repo`")
    owner = repo.split("/", 1)[0].lower()

    source = raw.get("source")
    if source not in VALID_SOURCES:
        raise MarketError(f"{path}: `source` must be `official` or `third_party`")
    if source == "official" and owner not in OFFICIAL_ORGS:
        raise MarketError(
            f"{path}: `source: \"official\"` is only allowed for official PersonAI-Official repositories"
        )
    if source == "third_party" and pack_id.startswith(RESERVED_OFFICIAL_PREFIXES):
        raise MarketError(
            f"{path}: third-party packs cannot use reserved prefix `tron.*` or `framework.*`"
        )

    raw_category = raw.get("category")
    if raw_category is not None and (not isinstance(raw_category, str) or not raw_category.strip()):
        raise MarketError(f"{path}: `category` must be null or a non-empty string")
    category = raw_category.strip() if isinstance(raw_category, str) else None

    raw_categories = raw.get("categories")
    if raw_categories is not None:
        if not isinstance(raw_categories, list):
            raise MarketError(f"{path}: `categories` must be an array of non-empty strings")
        categories: list[str] = []
        for item in raw_categories:
            if not isinstance(item, str) or not item.strip():
                raise MarketError(f"{path}: each item in `categories` must be a non-empty string")
            normalized_item = item.strip()
            if normalized_item not in categories:
                categories.append(normalized_item)
        if category is not None and category not in categories:
            raise MarketError(
                f"{path}: `category` (`{category}`) must be included in `categories` ({categories})"
            )
        if category is None and categories:
            category = categories[0]
    else:
        categories = [category] if category is not None else []

    author = raw.get("author", "")
    if not isinstance(author, str):
        raise MarketError(f"{path}: `author` must be a string")

    readme_url = raw.get("readmeUrl")
    if readme_url is not None:
        if not isinstance(readme_url, str) or not is_repo_raw_url(readme_url, repo):
            raise MarketError(
                f"{path}: `readmeUrl` must start with `https://raw.githubusercontent.com/{repo}/`"
            )

    # Tier model: `platform` and `runtime` are the first-class, authoritative
    # fields. `platformScope` and `platforms` are the compatibility projection
    # consumed by existing clients; they are derived here (or, when supplied,
    # must exactly match the derived values).
    platform = raw.get("platform")
    if not isinstance(platform, str) or not platform.strip():
        raise MarketError(
            f"{path}: `platform` is required: `any` or `<os>-<arch>` (for example `macos-aarch64`)"
        )
    platform = platform.strip()
    runtime = raw.get("runtime")
    if runtime not in VALID_RUNTIMES:
        raise MarketError(f"{path}: `runtime` must be `declarative`, `wasm` or `native`")
    try:
        derived_scope, derived_platforms = derive_platform_metadata(platform)
    except MarketError as err:
        raise MarketError(f"{path}: {err}") from err
    if runtime == "native" and platform == PLATFORM_ANY:
        raise MarketError(f"{path}: `runtime: \"native\"` requires a platform-specific `<os>-<arch>`")
    if runtime != "native" and platform != PLATFORM_ANY:
        raise MarketError(f"{path}: `runtime: \"{runtime}\"` requires `platform: \"any\"`")

    platform_scope = raw.get("platformScope", derived_scope)
    if platform_scope not in VALID_PLATFORM_SCOPES:
        raise MarketError(f"{path}: `platformScope` must be `universal` or `platform_specific`")
    if platform_scope != derived_scope:
        raise MarketError(
            f"{path}: `platformScope` is derived from `platform: \"{platform}\"` as "
            f"`{derived_scope}`, got `{platform_scope}`"
        )

    platforms = raw.get("platforms", derived_platforms)
    if not isinstance(platforms, list):
        raise MarketError(f"{path}: `platforms` must be an array")
    normalized_platforms: list[dict[str, str]] = []
    for target in platforms:
        if not isinstance(target, dict):
            raise MarketError(f"{path}: each item in `platforms` must be an object")
        os_name = target.get("os")
        arch = target.get("arch")
        platform_key = target.get("platformKey")
        if os_name not in VALID_OS:
            raise MarketError(f"{path}: invalid platform os `{os_name}`")
        if not isinstance(arch, str) or not arch.strip():
            raise MarketError(f"{path}: invalid platform arch `{arch}`")
        if not isinstance(platform_key, str) or not platform_key.strip():
            raise MarketError(f"{path}: invalid platformKey `{platform_key}`")
        normalized_platforms.append(
            {
                "os": os_name,
                "arch": arch.strip(),
                "platformKey": platform_key.strip(),
            }
        )
    if normalized_platforms != derived_platforms:
        raise MarketError(
            f"{path}: `platforms` does not match the projection derived from "
            f"`platform: \"{platform}\"`"
        )

    asset_prefix = raw.get("assetNamePrefix")
    if asset_prefix is not None and (not isinstance(asset_prefix, str) or not asset_prefix.strip()):
        raise MarketError(f"{path}: `assetNamePrefix` must be a non-empty string when present")

    return {
        "packId": pack_id,
        "name": name.strip(),
        "description": description_i18n,
        "repo": repo,
        "source": source,
        "category": category,
        "categories": categories,
        "author": author.strip() or repo.split("/", 1)[0],
        "readmeUrl": readme_url.strip() if isinstance(readme_url, str) else None,
        "platform": platform,
        "runtime": runtime,
        "platformScope": platform_scope,
        "platforms": normalized_platforms,
        "assetNamePrefix": asset_prefix.strip() if isinstance(asset_prefix, str) else None,
        "includePrereleases": bool(raw.get("includePrereleases", False)),
    }


def is_repo_raw_url(url: str, repo: str) -> bool:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme != "https" or parsed.netloc.lower() != "raw.githubusercontent.com":
        return False
    segments = [seg for seg in parsed.path.split("/") if seg]
    return len(segments) >= 4 and f"{segments[0]}/{segments[1]}".lower() == repo.lower()


def is_repo_release_download_url(url: str, repo: str) -> bool:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
        return False
    segments = [seg for seg in parsed.path.split("/") if seg]
    return (
        len(segments) >= 5
        and f"{segments[0]}/{segments[1]}".lower() == repo.lower()
        and segments[2] == "releases"
        and segments[3] == "download"
        and url.lower().endswith(".zip")
    )


def validate_manifest_against_pack(
    pack: dict[str, Any],
    manifest: Any,
    archive: dict[str, Any] | None = None,
) -> None:
    if not isinstance(manifest, dict):
        raise MarketError("manifest.json must be a JSON object")
    if manifest.get("manifest_version") != 1:
        raise MarketError(f"Unsupported manifest_version: {manifest.get('manifest_version')}")
    if manifest.get("id") != pack["packId"]:
        raise MarketError(
            f"manifest.id `{manifest.get('id')}` does not match packId `{pack['packId']}`"
        )
    version = manifest.get("version")
    if not isinstance(version, str) or not version.strip():
        raise MarketError("manifest.version must be a non-empty string")
    # `platform`/`runtime` stay optional inside manifest_version 1 for backwards
    # compatibility, but whenever present they must agree with the registry tier.
    declared_platform = manifest.get("platform")
    if declared_platform is not None and declared_platform != pack["platform"]:
        raise MarketError(
            f"manifest.platform `{declared_platform}` does not match pack platform `{pack['platform']}`"
        )
    declared_runtime = manifest.get("runtime")
    if declared_runtime is not None and declared_runtime != pack["runtime"]:
        raise MarketError(
            f"manifest.runtime `{declared_runtime}` does not match pack runtime `{pack['runtime']}`"
        )
    backend = manifest.get("backend")
    runtime = pack["runtime"]
    file_names = set(archive.get("fileNames") or []) if archive is not None else None

    if runtime in ("declarative", "wasm") and archive is not None:
        native_files = archive.get("nativeFiles") or []
        if native_files:
            raise MarketError(
                f"`platform: \"any\"` / `runtime: \"{runtime}\"` archive must not contain "
                f"native executables: {', '.join(sorted(native_files))}"
            )

    if runtime == "declarative":
        if pack["platform"] != PLATFORM_ANY:
            raise MarketError("Declarative packs must declare `platform: \"any\"`")
        if backend is not None:
            raise MarketError(
                "Declarative (`runtime: \"declarative\"`) pack manifest must not declare `backend`"
            )
    elif runtime == "wasm":
        if pack["platform"] != PLATFORM_ANY:
            raise MarketError("WASM packs must declare `platform: \"any\"`")
        if not isinstance(backend, dict) or backend.get("kind") != "wasm":
            raise MarketError(
                "WASM pack manifest must declare `backend` with `kind: \"wasm\"`"
            )
        module = backend.get("module")
        if (
            not isinstance(module, str)
            or not module.lower().endswith(".wasm")
            or not is_safe_relative_path(module)
        ):
            raise MarketError("manifest.backend.module must be a safe relative `.wasm` path")
        if archive is not None:
            if module not in file_names:
                raise MarketError(f"WASM module `{module}` is missing from the ZIP archive")
            header = (archive.get("wasmHeaders") or {}).get(module)
            if header != "0061736d":
                raise MarketError(
                    f"ZIP entry `{module}` is not a WebAssembly module (expected \\x00asm header)"
                )
    elif runtime == "native":
        if pack["platform"] == PLATFORM_ANY:
            raise MarketError("Native packs must declare a platform-specific `<os>-<arch>`")
        if not isinstance(backend, dict) or not isinstance(backend.get("executables"), dict):
            raise MarketError("Platform-specific pack manifest must declare `backend.executables`")
        if backend.get("kind") not in (None, "native"):
            raise MarketError("Native pack manifest `backend.kind` must be `native` or omitted")
        executables = backend["executables"]
        for target in pack["platforms"]:
            platform_key = target["platformKey"]
            if platform_key not in executables:
                raise MarketError(
                    f"manifest.backend.executables is missing `{platform_key}`"
                )
            executable = executables[platform_key]
            if not is_safe_relative_path(executable):
                raise MarketError(
                    f"manifest.backend.executables.`{platform_key}` is not a safe relative path"
                )
            if archive is not None and executable not in file_names:
                raise MarketError(
                    f"manifest.backend.executables.`{platform_key}` (`{executable}`) is missing from the ZIP archive"
                )
    else:
        raise MarketError(f"Unsupported runtime tier `{runtime}`")


def load_all_packs(packs_dir: Path) -> list[dict[str, Any]]:
    if not packs_dir.is_dir() or packs_dir.is_symlink():
        raise MarketError(f"Missing or invalid packs directory: {packs_dir}")
    for entry in sorted(packs_dir.rglob("*")):
        if entry.is_symlink():
            raise MarketError(f"Symlinks are not allowed under packs/: {entry}")
        if entry.parent != packs_dir or not entry.is_file() or entry.suffix != ".json":
            raise MarketError(
                f"Only top-level .json files are allowed under packs/: {entry.relative_to(packs_dir)}"
            )
    files = sorted(packs_dir.glob("*.json"))
    packs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for file_path in files:
        pack = validate_pack_definition(file_path)
        if pack["packId"] in seen_ids:
            raise MarketError(f"Duplicate packId `{pack['packId']}`")
        seen_ids.add(pack["packId"])
        packs.append(pack)
    return packs


def collect_pack_releases(
    client: GitHubClient,
    pack: dict[str, Any],
    existing_releases: dict[tuple[str, str], dict[str, Any]] | None = None,
    max_releases: int | None = None,
    force_inspect: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    repo = pack["repo"]
    repo_meta = client.get_repo(repo)
    raw_releases = client.get_releases(repo)
    if not pack["includePrereleases"]:
        raw_releases = [r for r in raw_releases if not r.get("prerelease", False)]
    if max_releases is not None:
        raw_releases = raw_releases[:max_releases]

    resolved_releases: list[dict[str, Any]] = []
    seen_versions: set[str] = set()
    prefix = pack.get("assetNamePrefix")

    for rel in raw_releases:
        tag = str(rel.get("tag_name") or "").strip()
        if not tag:
            continue
        assets = rel.get("assets") or []
        zip_assets = [
            a
            for a in assets
            if isinstance(a, dict)
            and isinstance(a.get("name"), str)
            and a["name"].lower().endswith(".zip")
            and isinstance(a.get("browser_download_url"), str)
            and is_repo_release_download_url(a["browser_download_url"], repo)
        ]
        if prefix:
            prefixed = [a for a in zip_assets if a["name"].startswith(prefix)]
            if prefixed:
                zip_assets = prefixed
        if not zip_assets:
            continue

        sums_asset = next(
            (a for a in assets if str(a.get("name") or "").upper() == "SHA256SUMS"),
            None,
        )
        sums: dict[str, str] | None = None

        for asset in zip_assets:
            asset_name = asset["name"]
            asset_url = asset["browser_download_url"]
            size = int(asset.get("size") or 0)
            if size <= 0 or size > MAX_PACK_ZIP_BYTES:
                continue

            api_digest = str(asset.get("digest") or "").strip().lower()
            api_sha = api_digest.removeprefix("sha256:") if api_digest.startswith("sha256:") else ""

            reused = None
            if not force_inspect and existing_releases:
                for (existing_pack_id, _ver), candidate in existing_releases.items():
                    if (
                        existing_pack_id == pack["packId"]
                        and candidate.get("assetUrl") == asset_url
                        and candidate.get("fileSize") == size
                        and (not api_sha or candidate.get("sha256") == api_sha)
                        # Only reuse an archive inspected under the exact same tier.
                        # Entries generated before the tier model existed (no
                        # `platform`/`runtime`) are re-inspected once.
                        and candidate.get("platform") == pack["platform"]
                        and candidate.get("runtime") == pack["runtime"]
                    ):
                        reused = candidate
                        break

            if reused is not None:
                manifest = reused["manifest"]
                sha256 = reused["sha256"]
                file_size = reused["fileSize"]
                signing_key_id = reused.get("signingKeyId")
                # Defense in depth for cached entries: the stored manifest must
                # still satisfy the current tier's static rules.
                validate_manifest_against_pack(pack, manifest)
            else:
                inspected = client.inspect_zip(asset_url)
                manifest = inspected["manifest"]
                if manifest.get("id") != pack["packId"]:
                    continue
                validate_manifest_against_pack(pack, manifest, archive=inspected)
                sha256 = inspected["sha256"]
                file_size = inspected["fileSize"]
                signing_key_id = inspected["signingKeyId"]
                if api_sha and api_sha != sha256:
                    raise MarketError(
                        f"GitHub digest mismatch for {asset_url}: API {api_sha} != {sha256}"
                    )
                if sums_asset and sums is None:
                    sums = client.get_sha256_sums(sums_asset["browser_download_url"])
                if sums and asset_name in sums and sums[asset_name] != sha256:
                    raise MarketError(
                        f"SHA256SUMS mismatch for {asset_url}: {sums[asset_name]} != {sha256}"
                    )

            version = str(manifest["version"]).strip()
            if version in seen_versions:
                continue
            seen_versions.add(version)

            resolved_releases.append(
                {
                    "version": version,
                    "tag": tag,
                    "assetName": asset_name,
                    "assetUrl": asset_url,
                    "sha256": sha256,
                    "fileSize": file_size,
                    "downloads": asset.get("download_count"),
                    "releaseNotes": (rel.get("body") or "").strip() or None,
                    "signingKeyId": signing_key_id,
                    "platform": pack["platform"],
                    "runtime": pack["runtime"],
                    "platformScope": pack["platformScope"],
                    "platforms": pack["platforms"],
                    "manifest": manifest,
                }
            )
            break

    return repo_meta, resolved_releases
