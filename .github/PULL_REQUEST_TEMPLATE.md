## Capability Pack Submission

- Pack ID: `...`
- GitHub Repository: `owner/repo`
- `platform`: `any` / `<os>-<arch>` (for example `macos-aarch64`)
- `runtime`: `declarative` / `wasm` / `native`

### Checklist

- [ ] Added `packs/<packId>.json` (filename matches `packId`)
- [ ] Did **not** modify `index.json` manually
- [ ] `"source"` is `"third_party"` and `packId` does not use reserved prefixes (`tron.*`, `framework.*`)
- [ ] Repository has at least one published non-draft GitHub Release with a `.zip` archive (`<= 128 MiB`) containing a valid `manifest.json` at its root
- [ ] `platform` and `runtime` are declared; `platformScope` and `platforms`, if present, match the values derived from `platform` (`platformScope`/`platforms` are optional because CI derives them)
- [ ] `runtime: "declarative"` ⇒ `platform: "any"`, no `backend`, no native binaries in the ZIP
- [ ] `runtime: "wasm"` ⇒ `platform: "any"`, `backend.kind: "wasm"`, the declared `.wasm` module is in the ZIP with a `\x00asm` header, no native binaries
- [ ] `runtime: "native"` ⇒ `platform: "<os>-<arch>"`, `backend.executables` matches the derived `platformKey`, and the ZIP ships that executable
- [ ] **`native` packs only**: `runtime: "native"` is justified by OS-level / keyboard-mouse / screenshot / local sandbox / hardware capability. Native packs never auto-merge; a maintainer must explicitly confirm this justification and merge manually.
- [ ] `readmeUrl` (if provided) points to `https://raw.githubusercontent.com/<owner>/<repo>/...`
