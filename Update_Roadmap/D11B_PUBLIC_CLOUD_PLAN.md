# D11b — Built-in public cloud configuration plan

Status: public project values prepared; maintainer confirmed a prior normal Windows build works without an adjacent .env; the final candidate and full cloud workflows remain unverified; no cloud deployment or release authorised.

## Goal and security boundary

Ship a desktop build that can discover the intended Supabase project without a user-maintained .env. The built-in URL and publishable key are public, inspectable values, not secrets. Never bundle a service-role/secret key, JWT signing secret, database password, user token, or a real .env. Cloud access remains subject to authentication, RLS, storage policies and server-side authorization; this change does not repair or certify the previously identified D04 cloud risks. Offline/local operation must continue with no network or configuration.

## Before implementation

1. Preserve existing process/.env overrides, opt-out and interval semantics; use bundled public values only as a matching pair. Avoid combining one overridden field with a different project's built-in field.
2. Prepare explicit, validated release-time injection of only a project URL and modern publishable key. Do not scrape a user's .env or inject inherited unrelated variables. Fail closed for missing or secret-looking keys. No public configuration JSON is tracked in the source repository.
3. Bundle the resulting public file with PyInstaller, keeping real .env external and excluded from release; document that public config can be extracted, not encrypted.
4. Unit-test precedence, incomplete pairs, disabling cloud, offline behavior, validation, and packaging paths; test old legacy overrides as before. No real credentials or production data in tests.
5. Real cloud login/sync, RLS policies, Windows PyInstaller executable and final release contents require target-project/Windows verification; do not claim success until run. Maintainer needs to provide or locally inject the public URL and publishable key, not any secret. No Android changes.

## Release operator procedure (not run with real project values)

1. Obtain the **public** project HTTPS origin and modern `sb_publishable_` key from the Supabase project's Connect/API settings. Never use a secret/service role key or ask users to share a secret. The simple prefix check is a safety guard, not proof of server permissions or that a string is non-secret.
2. From the repository root run `python scripts/prepare_public_cloud.py --url https://PROJECT.supabase.co --publishable-key sb_publishable_PUBLIC_VALUE` with the actual public values substituted. It writes the Git-ignored `.release-public-cloud/public_cloud.json`; it does not read `.env`.
3. In PowerShell, set `$env:CRAFTLIFE_BUNDLE_PUBLIC_CLOUD="1"`, then `pyinstaller --noconfirm CraftLife.spec`. Direct `pyinstaller` requires this opt-in; the normal `scripts/build.ps1` now opts in automatically when the prepared file exists. An unconfigured build embeds no public configuration file. Remove the opt-in after building with `Remove-Item Env:CRAFTLIFE_BUNDLE_PUBLIC_CLOUD`. Verify the resulting packaged public file, absence of `.env` and secrets, then test on Windows without `.env` and against the intended project. Retain public config only if intentionally needed for the next build; remove stale generated directory otherwise.
4. Process environment / external `.env` takes precedence. Both URL and key must be supplied together or cloud remains unconfigured; this prevents accidental mixing across projects. `CRAFTLIFE_CLOUD_ENABLED=0` disables cloud even with bundled settings.

The maintainer supplied a project URL and publishable key. These were placed only in the Git-ignored generated build file; no public configuration JSON is tracked in the repository. A public authentication health endpoint returned HTTP 200, without a user login or data mutation. This does not prove login, RLS policies, sync or packaged Windows operation. Existing D04 sync/role/policy limitations remain; no full-cloud or security certification is implied.

## Verification evidence

Focused Python run: 56 tests, 1 skipped, remaining passed. Tests cover builtin fallback, complete/partial override, explicit off, malformed/missing file, format rejection and D04/cloud regressions. A fake public-only config was generated, confirmed Git-ignored and deleted; a fake secret-prefix input was rejected. Five selected gates passed (syntax, types, i18n, database, API) after installing absent npm dependencies. These checks do not prove validity of a real key, server authorization, live sync, or PyInstaller execution on Windows.

## Maintainer revision

Public values have been prepared in the ignored `.release-public-cloud/public_cloud.json` for the next deliberately opted-in build. The values are not encrypted: anyone with the generated file or shipped binary can inspect them, as expected for a publishable key. Never force-add the generated file or ship `.env`. Direct PyInstaller builds require the flag; the normal build script sets it when configuration is available. A simulated PyInstaller resource lookup found a configured cloud client with cloud enabled and the default 60-second interval. Live auth health returned HTTP 200; no credentials, account login, data writes, policy audit, Windows .exe, or multi-device sync were tested. Focused tests: 56 run, 1 skipped.

## Repository policy revision

At the maintainer's request, no `public_cloud.json` is uploaded to the source repository. The generated build-time file remains Git-ignored. Normal builds omit it and run unconfigured unless external environment is supplied. Explicit release builds include the generated public file in the application bundle, where its contents are readable; this is required for cloud configuration without an external .env. Do not force-add either file to Git.

## Normal Windows build follow-up

The standard `scripts/build.ps1` now automatically opts into bundled public cloud configuration when the ignored `.release-public-cloud/public_cloud.json` exists. If absent, it warns that the resulting build needs external configuration; it does not invent project credentials. When selected, the script checks that PyInstaller succeeds and the public configuration is present in the output. The PyInstaller spec still validates the public values and the JSON is inspectable. This modified script has not been executed on Windows in the sandbox; maintainer acceptance is required.
