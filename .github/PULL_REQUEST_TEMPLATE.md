## Capability Pack Submission

- Pack ID: `...`
- GitHub Repository: `owner/repo`
- Platform Scope: `universal` / `platform_specific`

### Checklist

- [ ] Added `packs/<packId>.json` (filename matches `packId`)
- [ ] Did **not** modify `index.json` manually
- [ ] `"source"` is `"third_party"` and `packId` does not use reserved prefixes (`tron.*`, `framework.*`)
- [ ] Repository has at least one published non-draft GitHub Release with a `.zip` archive (`<= 128 MiB`) containing a valid `manifest.json` at its root
- [ ] `platformScope` and `platforms` match `manifest.json` (`backend.executables`)
- [ ] `readmeUrl` (if provided) points to `https://raw.githubusercontent.com/<owner>/<repo>/...`
