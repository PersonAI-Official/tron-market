# Tron Market (`PersonAI-Official/tron-market`)

Official GitHub registry index for **Tron** capability packs.

- **Index URL**: `https://raw.githubusercontent.com/PersonAI-Official/tron-market/main/index.json`
- **No login required**: Tron reads `index.json` directly (with ETag caching & mirror support) and downloads capability `.zip` archives from each pack repository's GitHub Releases.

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
│       ├── pr-automerge.yml   # Squash-merges pure new pack PRs after maintainer approval & green checks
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

### 1. Publish a GitHub Release in your own repository

Your repository (e.g. `alice/tron-pack-weather`) must publish a GitHub Release containing a `.zip` archive whose root includes a valid `manifest.json` (`manifest_version: 1`):

- **Universal packs** (Skills / MCP / Pages / Resources without a native `backend`): publish a single `.zip` and declare `"platformScope": "universal"`, `"platforms": []`.
- **Platform-specific packs** (with native `backend.executables`): publish `.zip` archives per target platform and declare `"platformScope": "platform_specific"` with matching `platforms` entries:
  - `os`: `"macos"` | `"windows"` | `"linux"` | `"wsl"`
  - `arch`: `"aarch64"` | `"x86_64"`
  - `platformKey`: `"{arch}-{os_runtime}"` (e.g. `"aarch64-macos"`, `"x86_64-windows"`, `"x86_64-linux"`; `wsl` uses `"x86_64-linux"`).
- Each `.zip` archive must be `<= 128 MiB`.
- `packId` must match `[A-Za-z0-9._-]+` (not starting with `.`, length `1..=128`), and third-party PRs cannot claim reserved prefixes (`tron.*`, `framework.*`).

### 2. Add `packs/<packId>.json` and open a PR

Do **not** edit `index.json` manually — it is generated automatically by CI.

Create `packs/<packId>.json` (the filename must match `<packId>.json`):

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
  "platformScope": "universal",
  "platforms": []
}
```

Optional field:
- `assetNamePrefix` (string): if one repository publishes multiple platform packs in the same Release (e.g. `tron.computer-use.macos-aarch64-0.5.1.zip`), `scripts/build_index.py` matches assets by reading `manifest.json` inside each `.zip`, and `assetNamePrefix` speeds up filtering before downloading.

### 3. Wait for verification, review & index sync

1. `pr-check.yml` runs unprivileged offline schema validation on the PR.
2. `pr-gate.yml` runs from trusted `main` (extracting only `packs/*.json` as data), verifies the upstream repository, `readmeUrl`, GitHub Release `.zip` archive (`<= 128 MiB`), embedded `manifest.json`, `SHA256SUMS`, and platform declarations.
3. Once a maintainer approves the PR on the latest commit (and all changed files are strictly newly added `packs/*.json`), `pr-automerge.yml` automatically squash-merges it.
4. `build-index.yml` runs on schedule every 12 hours (or via manual `workflow_dispatch`) to update `index.json`. Future releases in your repository are synced automatically every 12 hours — you do not need a new PR for every version bump.

---

## Local Verification

```bash
python3 scripts/validate_packs.py
```
