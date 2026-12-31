# D11 — Environment example plan

Scope: desktop repository only. Inventory configuration reads and deployment files; distinguish desktop publishable values from server-only secrets and test tooling. Create an example with blank secrets and real defaults, explicitly document how values are loaded, and do not change user's `.env`, Android, or deploy cloud. Verify git ignore rules, placeholder safety, local/offline operation with a fresh temporary database, configuration tests, and document untested platforms. Update README, updater, release draft and report results before requesting acceptance.

## Inventory and caveats

Desktop cloud_config.py loads optional .env via python-dotenv, without overriding inherited environment. Desktop overrides are read in api_server.py, MainPyQt6.py, web_shell.py and music_downloader.py; some are read before .env is loaded and must be set as process environment. studio_api.py reads optional GEMINI_API_KEY. Server-only variables come from rules_auth.py, rules_guard.py, storage_postgres.py and docker-compose.yml. Test-only variables include CRAFTLIFE_LEGACY_DB and USER_TOKEN; OS/Qt variables are not CraftLife credentials. Dockerfile defines CRAFTLIFE_DATA_DIR but database.get_db_path does not read it; this is an existing deployment discrepancy, not a supported desktop setting. Supabase Edge Functions use server-injected service role credentials; never put them in desktop configuration. Docker/Windows/native GUI operation not validated in this phase. No actual secrets were read, copied or printed.

## Evidence

Four D11 tests, 19 schema tests and 12 API-auth tests passed (35 total), including isolated dotenv loading and environment precedence with python-dotenv installed separately for testing. An isolated API/SQLite smoke with cloud explicitly disabled returned health HTTP 200, created a temporary user, and passed SQLite integrity_check. `.env` and `.env.local` are ignored; `.env.example` is not ignored. The smoke does not verify Windows, PyQt, cloud connectivity or all app features without a network. Full regression and release gates remain D12 responsibilities.
