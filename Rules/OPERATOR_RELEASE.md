# CraftLife Desktop v2.0.1 — "Growth & Guild" release operator runbook

**Status:** source prepared as 2.0.1; not published by this workspace. This is a desktop-only release. Android remains v2.0.0; do not change or deploy Android or Supabase as part of this release. The previous v2.0.0 multi-platform procedure is preserved at `Rules/OPERATOR_RELEASE_v2.0.0_ARCHIVE.md` for historical reference, not as current instructions.

## 1. Version anchors and preconditions

| Anchor | Expected |
|---|---|
| `updater.py` / `APP_VERSION` | `2.0.1` |
| `web/package.json` | `2.0.1` |
| `packages/craftlife-core/package.json` | `2.0.1` |
| `package-lock.json` workspace entries | `2.0.1` |
| Android client | unchanged at `2.0.0` |

Review `Update_Roadmap/RELEASE_NOTES_v2.0.1.md`, `D12_RELEASE_PLAN.md` and `COMMIT_MANIFEST_v2.0.1.md`. Review actual staging with `git diff --cached` and confirm there are no secrets or user data. A clean tree and a commit require actual commit authorization; do not move or overwrite any public tag without explicit authorization. No tag, commit or release is implied by this document.

The maintainer reports a previous Windows build works without an adjacent `.env`; the final release build after the latest source changes must be rebuilt and checked. D04 cloud conflict issues remain open. SQLite backup and restore must be verified; PostgreSQL/pgTAP and legacy fixture checks were unavailable or partially skipped in the sandbox.

## 2. Prepare and build on Windows

1. Back up the complete user database consistently and verify restoration. Do not copy a live WAL database without a consistent backup method.
2. Install Python, Node, and dependencies per `scripts/build_windows.md`. Use the desktop repository root. For no-`.env` cloud builds, prepare the **public** URL and `sb_publishable_` key using `scripts/prepare_public_cloud.py`; the ignored `.release-public-cloud/public_cloud.json` must be present. Never use a service-role/secret key. The public values are inspectable in the packaged app.
3. Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build.ps1
```

The script detects prepared public cloud configuration and includes it. If absent, it warns and builds an app that requires external cloud configuration. The build produces `dist\CraftLife\CraftLife.exe` and companion files; do not move the exe alone.
4. With the whole folder in a clean test location and no adjacent `.env`, test startup, offline operation, cloud configuration, login, and representative actions using a test account. Test whether permissions, Windows notification delivery, backups and recovery meet release requirements. Record results; do not infer full cloud correctness from connectivity.

## 3. Inspect and package

Only after the final build passes: inspect `dist\CraftLife` for `.env`, environment backups, SQLite databases and journal files, user data, log files, private tokens, service-role keys, server secrets and stray test artifacts. The public `public_cloud.json` is expected within the bundle; it is not secret and must contain only the intended public URL/key. A filename scan is not a content audit. Never publish the source-changes ZIP as the application binary.

Make a ZIP containing the **contents** of `dist\CraftLife` at archive root (so `CraftLife.exe` is at root); do not bundle a real `.env`, database, backups or logs. Compute SHA-256 for the actual ZIP:

```powershell
Get-FileHash .\craftlife-2.0.1.zip -Algorithm SHA256
```

No checksum or package is asserted here; record the actual result after building.

## 4. Publish only with authorization

After verification and explicit approval, use title `CraftLife v2.0.1 — "Growth & Guild"` and tag `v2.0.1` on the reviewed desktop release commit, the body from `Update_Roadmap/RELEASE_NOTES_v2.0.1.md`, the actual ZIP and its SHA-256. Do not force-move an existing tag. Confirm the download, checksum, upgrade and rollback strategy on a separate test environment. Do not upload, apply Supabase migrations, or modify Android without separate permission.
