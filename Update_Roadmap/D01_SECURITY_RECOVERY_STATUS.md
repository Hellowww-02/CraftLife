# D01 — Security Recovery Implementation Status

Date: 2026-12-02. **Implementation in progress; not release-ready.**

## Changes

- New security answers use the existing salted PBKDF2 password hash with a `security_exact_v1$` prefix. Case, punctuation and leading/trailing whitespace are significant. Whitespace-only answers are rejected.
- Existing hashes keep their previous lowercase-and-trim comparison until replaced. Security-question recovery requires a replacement answer for such a legacy hash; successful password reset and answer replacement occur in the same SQLite update. Backup-code reset remains available.
- Profile web and PyQt answer inputs preserve whitespace; web and Qt recovery also preserve it. Security-answer inputs in the modified reset flow are masked.
- The local HTTP API exposes `POST /api/auth/security-question`, mapping IDs and known Indonesian/English stored question text to translation keys, with a fallback for other literal legacy questions. Web reset displays the selected question; PyQt reset resolves numeric IDs to labels. `POST /api/auth/reset` returns failure for failed password validation and validates before consuming a backup code. Recovery routes have an in-process per-IP rate limit.
- The verification runner's design gate now checks `Update_Rules/DESIGN.md`, reflecting the maintainer's documentation reorganization.

## Safety constraints

- The lookup reveals whether a username has a configured question and returns that question, as the feature necessarily does in this form. Evaluate account enumeration and a suitable distributed rate limit before exposing the API publicly. Per-IP in-process limits reset on restart and do not protect distributed/multi-replica deployments; the Qt local dialog is not covered by the HTTP limiter.
- After replacement, older CraftLife versions do not understand the versioned security-answer hash. Make a backup and ensure access to backup codes before rollback; do not represent downgrade as transparent.
- A legacy answer remains case-insensitive until the user replaces it. Replacement is required after security-question verification in both implemented Desktop flows; a separate backup-code recovery does not upgrade the answer. Case-sensitive behavior cannot be retroactively inferred from old hashes.
- No SQLite schema change or Supabase migration. The optional cloud and Android compatibility of the local authentication change have not been validated against a real deployment.

## Verification

- `python3 -m unittest tests.test_d01_security_answer -v`: 8 passed, including isolated live API cases for numeric/legacy questions, case sensitivity, upgrade requirement, backup-code consumption and HTTP rate limit.
- `python3 -m unittest tests.test_d01_security_answer tests.test_api_contract tests.test_database_schema tests.test_database_legacy tests.test_m13_pentest`: 62 run, 4 skipped, remaining passed. SQLite ResourceWarnings appeared.
- `python3 scripts/verify_gates.py --only regression`: 570 run, 35 skipped, remaining passed. The gate reports PASS despite skips; real legacy DB and other skipped coverage remain unverified.
- `python3 scripts/verify_gates.py --only python-syntax,types,build,i18n,api,api-routes,sync,frontend,smoke,cleanup,version-anchors,design,no-secrets`: initial run 12 pass, design failed from stale path; after correcting path, separate `--only design,database,database-legacy,supabase-sql,types-mobile` yielded 3 pass, 2 skip (Postgres binaries and mobile checkout/dependencies). Legacy database suite itself skips four real-archive tests.
- Core/web typecheck passed; frontend 42 core and 83 web tests passed; i18n 4,765 keys per language with scanner reporting zero missing. Web entry chunk `index-Qu7-vL5l.js`, 462.49 kB / gzip 144.88 kB, SHA-256 `6f9ddc786306f10d12ba4ac10a235cd22709068fca8603cb14989a8934ae26e9` (development build, not a release package).
- `python3 -m py_compile database.py api_server.py MainPyQt6.py translations.py` and `git diff --check`: pass.

## Outstanding before phase close

A Linux Qt offscreen probe was subsequently run on a temporary database: numeric question 1 displayed as the English question and a correct new answer advanced to password reset. This is not a Windows or full end-to-end GUI test. Playwright CLI and Chromium were installed temporarily and opened `about:blank`; no application UI flow was tested. Two more unit tests verify question mapping across all seven questions in both languages and that a stale answer cannot reset the password: `python3 -m unittest tests.test_d01_security_answer -v` ran 10 tests, all passed. PostgreSQL/pgTAP and actual legacy DB tests remain skipped. The user requested no Android changes, and the Android typecheck gate searched for a differently named directory; cross-client compatibility has not been established. Node 20 reported that current Supabase JS dependencies require Node 22+. No production cloud or Windows release test was performed. Finish the remaining browser, visual, rollback and target-platform checks before claiming the phase is complete or creating a release.
