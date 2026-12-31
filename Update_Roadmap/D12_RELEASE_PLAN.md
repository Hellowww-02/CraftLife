# D12 — Desktop 2.0.1 release preparation

Status: in progress; no publication, commit, tag or release packaging authorised. D10/D11b Python-mode confirmation was reported by the maintainer; native Windows executable and complete cloud workflows remain unverified.

1. Inventory all uncommitted D01–D11b changes, desktop version anchors, documentation and Android compatibility without changing Android. Preserve existing work and restore tracked generated files lost to workspace snapshot exclusion.
2. Run reproducible Python test modules sequentially, frontend typecheck/tests/build, i18n, database/API/sync/design/version and no-secret checks. Record exact skips and failures. Use isolated temporary databases; never inspect or modify user data.
3. Audit cloud and packaging, including no .env in release, opt-in public configuration, existing D04 limitations, SQLite backup and Android deferrals. No claims of real Windows, cloud authorization or cross-device safety without evidence.
4. Align release version anchors only at release close after verification, not while the package remains unverified. Update README, updater, release draft, roadmap and relevant guidance with clear findings and operator steps.
5. Request Windows executable/no-.env and optional cloud test evidence, then explicit publication/packaging approval. Do not publish or claim readiness while blocking conditions remain.

## Desktop verification — current run

- Sequential Python: 55 modules, 699 tests run, 37 skipped, no failures. Skips: 1 PyQt, 1 python-dotenv, 4 absent legacy DB, 22 PostgreSQL, 9 Android SQL. The python-dotenv check previously passed in a separately installed temporary test dependency; it was not installed for this run.
- Core and web tests: 42 + 91 passed; frontend typecheck and Vite build passed. After correcting stale cloud status text, focused i18n/config tests and frontend build/tests/typecheck were rerun.
- Selected release gates before the text correction: 14 passed, PostgreSQL SQL gate skipped (no local server). Following the correction, syntax/types/i18n/API/version/no-secrets gates passed again. Legacy gate's four fixture-dependent skips are not legacy upgrade verification.
- All three desktop version anchors still equal 2.0.0. They will not be bumped until release close. Android checkout cfd160deeb543154d871795fcf87cc2a283729f4 was unchanged. No tracked .env/database/log by filename; this check does not scan content or prove the release artifact is secret-free.
- Maintainer reports cloud works in Windows Python mode after updating cloud_config.py; no Windows .exe or clean-install no-.env test has been reported. No real cloud authorization policy or two-device sync audit completed. D04 remains a limited handoff; protect important data with verified backups and do not claim full conflict safety. D08/D09 cross-platform sync is deferred.
- Corrected two existing translated cloud-status messages that incorrectly stated a .env file was always required. This text does not change cloud configuration semantics.

## Blockers before release close

Real Windows release build and clean-folder smoke without .env, artifact secret/data inspection, migration/backup recovery verification against an approved legacy fixture, optional server SQL/policy validation, and maintainer decisions on the documented D04 risk remain outstanding. Do not tag, upload or claim release complete.

## Maintainer acceptance and candidate preparation

The maintainer reports the normal Windows build now works with cloud without an adjacent .env, after the public config was added by the revised build script. This is a user report about the prior build, not independent proof of authentication, sync, RLS or the final versioned candidate. Desktop app, web, shared-core and lockfile version anchors were updated to 2.0.1 at the maintainer's finish request; Android stays 2.0.0. The candidate is not published or tagged.

A build script defect could replace the newly exported public i18n catalog with an older source catalog; the stale copy was removed and failures now stop the build. The changed final build script and 2.0.1 candidate require a fresh Windows build and no-.env cloud test before release. Review the entire final artifact for credentials and user data; verify a complete, consistent database backup and restore, and review D04's accepted-but-unresolved cloud risks. Do not claim full release verification until those checks are done.

## Final candidate checks

After aligning version anchors and updating the build script, the sequential Python suite ran 56 modules / 702 tests with 37 skipped and no failures. The frontend core/web suite passed 42/91 tests, typecheck and build. Selected gate run: 14 passed, PostgreSQL/pgTAP skipped; the legacy gate includes four skipped tests. API smoke reported 2.0.1. No tracked secret/database/log filename was found, but neither tracked-content scanning nor final artifact inspection is implied. Windows PowerShell is unavailable here; the revised final build script has not been run on the target device. The previous no-.env Windows result was confirmed by the maintainer, before these final edits. No tag, release, upload or package was created.
