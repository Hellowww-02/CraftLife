# D02 — Notes to Learning: implemented

Date: 2026-12-02. D01 was confirmed successful by the user. D02 implementation and focused local verification are complete; this does not mean v2.0.1 is released or every target-platform release gate has been run.

## Outcome

- Desktop web and legacy Qt transfer the current editor state, including unsaved text and formatting, into a Learning source while keeping the original note untouched. A separate plain-text `content` remains available for AI chunking. The web flow awaits an affirmative server result and blocks duplicate submissions in flight.
- An idempotent additive migration adds `rich_html` and `rich_attachments` to `learning_sources`. Legacy text-only sources still open normally. Notebook/user and note/user ownership are checked for the rich transfer and source lookup.
- HTML and CSS are sanitized server-side. The web preview uses a sandboxed iframe with restrictive CSP; safe HTTP, HTTPS and mail links open separately. Scripts, unsafe schemes and unsupported active content are removed. The native Qt viewer uses read-only `QTextBrowser`.
- Note attachments, including files listed in the attachment panel, are copied into the source database row. Images are embedded in the preview; copied attachments can be downloaded from the Learning viewer even after the original note/file is deleted. Source lists omit the large snapshot columns; full content is loaded only for the selected source. Source deletion removes the stored copies with the row.
- Desktop and server dependencies declare `bleach[css]` and BeautifulSoup; Docker copies the module and PyInstaller lists it explicitly. Android repository was not modified.

## Constraints and compatibility

- Rich editor HTML is capped at 1 MB and total copied attachments plus additional embedded image bytes at 8 MiB. Missing files, unsupported image sources and oversized transfers fail visibly instead of silently losing data. Supported image formats are PNG, JPEG, GIF and WebP; SVG and remote image URLs are not embedded. Active/unsupported markup is stripped for security, so arbitrary external HTML and interactive embeds are not pixel-identical.
- Images and documents copied into Learning increase the local database size; backup the database before upgrade. Older app versions do not display the new rich columns and may not preserve them through export/import.
- Existing cloud snapshot `EXPORT_TABLES`/`SYNC_TABLES` do not include Learning sources. D02 does not add cloud sync or cross-device backup for them; this existing gap belongs to the cloud/backup work and must not be represented as solved.

## Verification

- Dedicated D02 tests: 8 passed, covering formatted content, separate AI text, two idempotent migrations/reopen, safe stripping, copied images and non-image attachments after original deletion, ownership, missing files, size limits, and old plain sources. Separate isolated offscreen Qt test passed for unsaved editor transfer and native formatted preview.
- Playwright Chromium local UI: created a note, transferred unsaved headings, bold/italic, list and table, viewed them in Learning; separately uploaded an image and text attachment, transferred them, deleted the original note, viewed the embedded image data and downloaded the text attachment with byte-for-byte comparison. Reloaded the page and reopened the Learning source successfully. Tests used a disposable DB. The final link-sandbox refinement was verified by sanitizer test/build, not a second complete UI walkthrough.
- Full regression split into 36 isolated module runs: 581 tests run, 36 skipped, 0 failing modules. The Qt module was skipped in this baseline environment and separately passed with temporary offscreen Qt dependencies. Some real legacy DB, PostgreSQL and other optional environment tests are skipped. SQLite ResourceWarnings were observed.
- Typecheck, frontend build and tests passed: 42 core and 83 web tests. Final main JS SHA-256 `c0b1c6bd36320b29fb49fd596e6f54f6fc90b1304b259988ea065fec4f116609` (development build, not a release artifact).
- Eleven selected i18n/database/API/sync/smoke/design/version/no-secret gates passed; the legacy gate contains four skipped real-fixture tests. First combined build/regression run exceeded the environment memory limit and was stopped; build was rerun successfully and the regression was split into independent processes.

## Remaining release-level checks

Windows packaged/PyInstaller build, full production-desktop visual validation, real legacy fixtures, PostgreSQL/Supabase, cloud sync and cross-device backup have not been verified here. No release was published. Link navigation, duplicate-click/offline-error behavior, all formatting combinations, and every target OS were not exhaustively tested in the UI; the implemented guard/error paths should be included in the final release QA.
