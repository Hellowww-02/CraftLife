# Build CraftLife Desktop v2.0.1 for Windows

End users get **one folder** `dist/CraftLife/` with `CraftLife.exe`. They do **not** install Node or run `npm`.

## Prerequisites (developer PC only)

- Python 3.10+
- Node.js 20+ (only to compile `web/`)
- `pip install -r requirements.txt PyQt6-WebEngine pyinstaller`
- After build, `dist\CraftLife\_internal\web\dist\index.html` **and/or** `dist\CraftLife\web\dist\index.html` must exist, plus `QtWebEngineProcess.exe`.

## Public cloud configuration

For a build with cloud available without an adjacent `.env`, prepare the ignored
`.release-public-cloud/public_cloud.json` using `scripts/prepare_public_cloud.py`
with the project URL and **publishable** key only. The normal build script
includes it automatically when present; if absent it warns that external cloud
configuration is needed. This public configuration can be read from the
package. Never include server secrets. See `Rules/OPERATOR_RELEASE.md`.

## Command

From the repo root:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build.ps1
```

This:

1. `npm run build` → `web/dist`
2. PyInstaller `--onedir` via `CraftLife.spec` (`--add-data` equivalent: `web/dist`)
3. Copies `web/dist` beside the exe and under `_internal`
4. Output: `dist\CraftLife\CraftLife.exe`

Runtime: exe starts `api_server` on `127.0.0.1:8765` and `QWebEngineView` loads that URL (static files, **not** Vite :3000).

Fallback (dev / broken WebEngine): `CRAFTLIFE_WEB_UI=0` opens legacy PyQt pages. Do **not** delete those pages.

## Do not

- `--optimize 2` or `--strip`
- commit `.env` or `craftlife.db`
- overwrite `%APPDATA%\CraftLife\craftlife.db` on update
- `copy_qtwebengine.py` unless you were asked
- `npm audit fix --force`

## Dev (not for users)

```powershell
py api_server.py
cd web; npm run dev
py MainPyQt6.py
```
