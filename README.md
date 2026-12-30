# Tron Market (`PersonAI-Official/tron-market`)

Official GitHub registry index for **Tron** capability packs.

- **Index URL**: `https://raw.githubusercontent.com/PersonAI-Official/tron-market/main/index.json`
- **No login required**: Tron reads `index.json` directly (with ETag caching & mirror support) and downloads capability `.zip` archives from each pack repository's GitHub Releases.

---

## Capability Tiers

Every pack declares a first-class **`platform`** and **`runtime`**. The Tier 2 / Tier 3
boundary is enforced by this registry's validation gate, so `platform: "any"` can never
ship a native binary.

| Tier | `platform` | `runtime` | Derived `platformScope` | Derived `platforms` | Artifact |
| --- | --- | --- | --- | --- | --- |
| **Tier 2a** declarative | `"any"` | `"declarative"` | `"universal"` | `[]` | `manifest.json` + `skills/` + optional static `pages/`, no `backend` |
| **Tier 2b** WASM sandbox | `"any"` | `"wasm"` | `"universal"` | `[]` | `manifest.json` + `wasm/<pack>.wasm` (WASI Preview 2), `backend.kind: "wasm"` |
| **Tier 3** native | `"<os>-<arch>"` (e.g. `"macos-aarch64"`) | `"native"` | `"platform_specific"` | one derived entry | `manifest.json` + platform executable(s) matched by `backend.executables` |

- `platform` is `"any"` or `"<os>-<arch>"`; `os` is one of `macos`, `windows`, `linux`, `wsl`
  and `arch` is a lowercase architecture token such as `aarch64` or `x86_64`.
- `runtime` is `"declarative"`, `"wasm"` or `"native"`.
- `declarative` / `wasm` **must** use `platform: "any"`; `native` **must** use a
  platform-specific `"<os>-<arch>"`. `platform: "any"` + `runtime: "native"` is rejected.
- `platform` and `runtime` are authoritative and are required in `packs/<packId>.json`.
  `platformScope` and `platforms` are the compatibility projection consumed by existing
  clients: CI **derives** them from `platform`. They may be omitted from a pack definition;
  if supplied they must exactly match the derived values.
- `platforms` entries use `{ "os", "arch", "platformKey" }`, where
  `platformKey = "<arch>-<os-runtime>"` (`wsl` runs Linux binaries, so its `platformKey` is
  `<arch>-linux`). Examples:
  - `macos-aarch64` → `{ "os": "macos", "arch": "aarch64", "platformKey": "aarch64-macos" }`
  - `windows-x86_64` → `{ "os": "windows", "arch": "x86_64", "platformKey": "x86_64-windows" }`
  - `linux-x86_64` → `{ "os": "linux", "arch": "x86_64", "platformKey": "x86_64-linux" }`
  - `wsl-x86_64` → `{ "os": "wsl", "arch": "x86_64", "platformKey": "x86_64-linux" }`
- Both `packs/<packId>.json` and the generated `index.json` expose `platform`, `runtime`,
  `platformScope` and `platforms`; release entries in `index.json` carry the same tier
  fields so a client can refuse a mismatched archive before downloading it.

### ZIP tier gate

`scripts/market_lib.py` inspects every release archive against its declared tier:

- **`platform: "any"` + `runtime: "declarative"`**: `manifest.backend` must be absent.
- **`platform: "any"` + `runtime: "wasm"`**: `manifest.backend.kind` must be `"wasm"`, and
  `manifest.backend.module` must be a safe relative path ending in `.wasm`. The module must
  exist in the ZIP and begin with the WebAssembly magic `\x00asm` (`0061736d`).
- **`platform: "<os>-<arch>"` + `runtime: "native"`**: `manifest.backend.executables` must
  contain the `platformKey` derived from `platform`, point at a safe relative path, and the
  archive must ship that executable. `backend.kind` may be `"native"` or omitted for
  compatibility with older native manifests.
- **Both `platform: "any"` runtimes reject native binaries**: every ZIP entry is scanned for
  `.exe` / `.dylib` / `.so` / `.dll` suffixes *and* for Mach-O, ELF or PE file headers. A
  file renamed to a harmless extension is still rejected.
- If a manifest declares `platform` / `runtime` they must agree with the registry entry.
  Manifest-level `platform` / `runtime` remain optional for `manifest_version: 1`
  compatibility with older native manifests.

### Tier 3 native gate

`runtime: "native"` is reserved for capabilities that genuinely need OS-level access:
keyboard/mouse/screenshot control, local sandboxing, hardware/GPU access or similarly heavy
native parsing. Native packs are **never auto-merged**. `pr-automerge.yml` refuses to
auto-merge any PR whose added pack declares `runtime: "native"`; a maintainer must confirm
the justification and merge the PR manually. The `Submission gate` check summary lists the
Tier 3 packs in the PR and repeats this requirement.

---

## Repository Structure

```text
.
├── .github/
│   ├── PULL_REQUEST_TEMPLATE.md
│   └── workflows/
│       ├── pr-check.yml       # Unprivileged static checks on pull_request
│       ├── pr-gate.yml        # Trusted main workflow_run gate (inspects GitHub Releases & .zip)
│       ├── pr-guard.yml       # Scheduled guard against .github/scripts tampering or skipped checks
│       ├── pr-automerge.yml   # Squash-merges pure new pack PRs after maintainer approval & green checks (never native)
│       └── build-index.yml    # Scheduled every 12h (and manual dispatch) to rebuild index.json
├── packs/
│   └── <packId>.json          # One registration manifest per capability pack
├── scripts/
│   ├── market_lib.py          # Shared validation, GitHub Release & ZIP inspection logic
│   ├── validate_packs.py      # PR & local validation entrypoint
│   └── build_index.py         # Index generator producing index.json
├── categories.json            # Default ordered categories list
└── index.json                 # Auto-generated registry index (Schema v1)
```

---

## How to Contribute a Capability Pack

### 1. Pick a tier and publish a GitHub Release in your own repository

Your repository (e.g. `alice/tron-pack-weather`) must publish a GitHub Release containing a
`.zip` archive whose root includes a valid `manifest.json` (`manifest_version: 1`):

- **Tier 2a — declarative (`platform: "any"`, `runtime: "declarative"`)**: publish a single
  `.zip` with `manifest.json` and optional `skills/` / `pages/` / resources. No `backend`,
  no compiled code.
- **Tier 2b — WASM (`platform: "any"`, `runtime: "wasm"`)**: publish a single `.zip` with
  `manifest.json`, `backend.kind: "wasm"`, a `.wasm` module (WASI Preview 2), and optional
  `skills/`. One archive runs on every platform.
- **Tier 3 — native (`platform: "<os>-<arch>"`, `runtime: "native"`)**: publish one `.zip`
  per target platform with a matching `manifest.backend.executables[platformKey]`. Only
  OS-level / input / sandbox / hardware capabilities belong here; native PRs require manual
  maintainer confirmation and never auto-merge.
- Each `.zip` archive must be `<= 128 MiB`.
- `packId` must match `[A-Za-z0-9._-]+` (not starting with `.`, length `1..=128`), and
  third-party PRs cannot claim reserved prefixes (`tron.*`, `framework.*`).

### 2. Add `packs/<packId>.json` and open a PR

Do **not** edit `index.json` manually — it is generated automatically by CI.

Declarative / WASM example (`platformScope` and `platforms` are intentionally omitted —
they are derived):

```json
{
  "packId": "alice.weather",
  "name": "Weather Tools",
  "description": "Query live weather forecasts and alerts.",
  "repo": "alice/tron-pack-weather",
  "source": "third_party",
  "category": "productivity",
  "author": "alice",
  "readmeUrl": "https://raw.githubusercontent.com/alice/tron-pack-weather/main/README.md",
  "platform": "any",
  "runtime": "declarative"
}
```

Native example:

```json
{
  "packId": "alice.screen-tools.macos-aarch64",
  "name": "Screen Tools · macOS (Apple Silicon)",
  "description": "Screenshot and keyboard automation for macOS.",
  "repo": "alice/tron-pack-screen-tools",
  "source": "third_party",
  "category": "automation",
  "author": "alice",
  "readmeUrl": "https://raw.githubusercontent.com/alice/tron-pack-screen-tools/main/README.md",
  "platform": "macos-aarch64",
  "runtime": "native",
  "assetNamePrefix": "alice.screen-tools.macos-aarch64-"
}
```

Optional fields:
- `categories` (string array): assign one or more categories to a pack (e.g.
  `["research", "productivity"]`). Duplicates are removed while preserving order. When
  `categories` is supplied and `category` is omitted, `category` is automatically derived as
  `categories[0]` for compatibility with older clients. When both are supplied, `category`
  must appear in `categories`.
- `category` (string or `null`): single primary category (legacy shorthand; normalized to
  `categories: [category]`). Default ordered categories in `categories.json`: `automation`,
  `avatars`, `design`, `development`, `knowledge`, `office`, `operations`, `productivity`,
  `research`, `testing`, `themes`, `tools`.
- `platformScope` / `platforms`: compatibility projection; if present they must equal what
  `platform` derives (the CI report and `index.json` always include the derived values).
- `assetNamePrefix` (string): if one repository publishes multiple platform packs in the same
  Release (e.g. `tron.computer-use.macos-aarch64-0.5.1.zip`), `scripts/build_index.py` matches
  assets by reading `manifest.json` inside each `.zip`, and `assetNamePrefix` speeds up
  filtering before downloading.
- `includePrereleases` (boolean, default `false`).

### 3. Wait for verification, review & index sync

1. `pr-check.yml` runs unprivileged offline schema validation on the PR.
2. `pr-gate.yml` runs from trusted `main` (extracting only `packs/*.json` as data), verifies
   the upstream repository, `readmeUrl`, GitHub Release `.zip` archive (`<= 128 MiB`),
   embedded `manifest.json`, `SHA256SUMS`, tier declarations and the ZIP tier gate above.
3. Once a maintainer approves the PR on the latest commit (and all changed files are strictly
   newly added `packs/*.json`), `pr-automerge.yml` automatically squash-merges it — except
   `runtime: "native"` packs, which always require manual confirmation and merge.
4. `build-index.yml` runs on schedule every 12 hours (or via manual `workflow_dispatch`) to
   update `index.json`. Future releases in your repository are synced automatically every
   12 hours — you do not need a new PR for every version bump.

---

## Local Verification

```bash
python3 scripts/validate_packs.py
# optional: inspect upstream releases and ZIP archives (needs network access / GITHUB_TOKEN)
python3 scripts/validate_packs.py --verify-remote
```

## License

<p>
  <a href="LICENSE">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="assets/mitna/logo-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="assets/mitna/logo-light.svg">
      <img alt="MITNA-1.0: MIT + NO ANTHROPIC License" src="assets/mitna/logo-dark.svg" height="40">
    </picture>
  </a>
  <br>
  <a href="LICENSE"><img alt="MITNA-1.0: NO ANTHROPIC" src="assets/mitna/badge.svg"></a>
</p>

[MIT + NO ANTHROPIC License (MITNA-1.0)](LICENSE) (`LicenseRef-MITNA-1.0`)
