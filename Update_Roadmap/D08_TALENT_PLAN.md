# D08 — Talent tree and progression: audit and implementation plan

Status: implementation and verification in progress. Maintainer explicitly chose desktop-local talents and deferred cross-device synchronization. The maintainer confirmed D07 successful; the testing environment for that confirmation was not specified.

## Existing behavior and hazards

- `database.py` defines 30 stable talent keys, two per tier for each of warrior, mage, archer, healer and rogue. Current cadence is one point per five levels; all nodes cost one. Tiers require level 5/10/15 and one node from the preceding tier. Retain stable keys and existing unlocks on upgrade.
- Unlock currently validates before its write transaction, allowing races for points. `change_class` checks seven-day cooldown but currently does not forfeit talents or points. `set_avatar` can also write class; inspect all call sites and imports before closing bypasses. Recalculation currently applies all talent rows regardless of class.
- Cloud refresh unions remote keys and resets spent to row count (`apply_cloud_talents`); old remote keys can restore forfeited talents. SQL RPC `unlock_talent_cloud` uses one point per node and wallet level, and `fetch_cloud_talents` returns all keys. The desktop GET refreshes automatically. Old cloud events or Android clients may reintroduce obsolete state. Never deploy cloud changes without explicit permission.
- React profile displays a basic tier list; it shows success after any HTTP 200 even if `result.ok` is false. Qt has its own existing tree and validation, so do not leave it misleading. Audit desktop settings, profile, onboarding, backup/import, outbox and synchronization paths before changes.
- The Android reference README describes server-authoritative talents; shared SQL contracts and old client behavior must be inspected read-only. Android changes are out of scope.

## Candidate progression, to be validated before coding

- Keep one point per five level milestones; tier 1/2/3 costs 1/2/3 points. Existing unlocks and current available balance must be grandfathered on upgrade, not retroactively repriced. A durable point ledger and a non-decreasing lifetime milestone watermark are needed to avoid farming on class switches and level decreases; verify rebirth's level semantics before finalizing. A class switch explicitly confirms that all unlocked and unspent points are forfeited and starts accrual only from future new milestones; preserve the seven-day cooldown. Same-class selection must not burn points.
- The existing 30 effects provide a baseline, but compare role-specific effects and impact at levels 5, 10, 15, 30, 60 and high levels with deterministic simulation. Do not claim balance until an explicit per-node table and simulation support it. Avoid introducing buff fields that the aggregator does not actually apply.
- `BEGIN IMMEDIATE` must cover point reads, class/epoch checks, prerequisites, unlock and spend. Class reset, watermark and removal must also be one transaction, with confirmation enforced at every caller. Recalculate derived buffs after commit and cover retry/crash behavior. Backup/import must preserve the new ledger without allowing stale imports or cloud unions to bypass the epoch.

## Compatibility decision required by implementation

Cloud currently has no epoch-aware reset contract. An optional migration must preserve old data and make reset and spend authoritative and atomic, reject stale epochs/outbox events and make old clients fail safely rather than silently restore lost nodes. If old-client compatibility cannot be guaranteed without modifying Android or deploying live SQL, do not claim cross-device support: expose an explicit safe limitation or ask the maintainer for a scope decision before enabling a destructive transition. Do not apply any SQL to a live service.

## UI and verification plan

- Draw class-specific nodes and edges, expose tier, cost, required level, prerequisite and disabled reasons in text, and support normal keyboard tab/activation, visible focus, screen-reader names, narrow viewports, all existing themes and reduced motion. Preserve Qt access and existing profile/class-change flows.
- Apply requested Vercel web-guidelines, image-to-code, Playwright CLI, UI/UX Pro Max and Make Interfaces Feel Better guidance; retain CraftLife design tokens and offline operation.
- Test fresh and old databases, rerun migrations, account and class switches, old rows and cloud replay, restore, concurrent unlocks, retries, insufficient points, prerequisites, high levels, rebirth and cooldown. Simulate all classes and balances; verify Python, API, React and existing regressions. Test browser workflows in both languages, narrow width, keyboard, themes and reduced motion. Report native Qt, `.exe`, real Supabase and Android-device tests separately.

## Initial implementation and checks

- `unlock_talent` now validates and spends in a single immediate SQLite transaction on an independent connection, retaining the existing one-point costs and existing cloud queue behavior until the compatibility design is resolved. Derived buff calculation and cloud enqueue still happen after commit; failure after commit is a separate recovery limitation.
- The React profile talent action now checks `result.ok` instead of reporting every HTTP 200 as success.
- D08 atomic tests exercise two simultaneous choices with one point, invalid/duplicate requests and rollback after an injected write error.
- `python3 -m unittest tests.test_d08_talent_atomic tests.test_m09b_rpg_server tests.test_d05_active_buffs` initially passed 27 tests before the rollback test was added; rerun results are recorded separately. `npm run typecheck`, `npm test` and `npm run build` passed. Full tree redesign, variable costs, balance, class reset, migration and end-to-end compatibility are not implemented.

- Added a responsive tier graph in the React profile with backend-supplied current costs and lock reasons, text states, keyboard-operable controls and both languages. This reflects existing one-point gameplay, not the planned tier-cost rebalance.
- The maintainer requested continuing without selecting the proposed sync scope. Preserve cloud features; do not silently switch to local-only or deploy live SQL. Versioned reconciliation remains unfinished.

- Most recent automated evidence: `python3 -m unittest tests.test_d08_talent_atomic tests.test_m09b_rpg_server tests.test_d05_active_buffs tests.test_api_contract`: 40 passed; `npm run typecheck`, `npm test` (42 core, 88 web), `npm run build`, and five selected gates passed. No interactive browser, Qt, packaged Windows, live Supabase or Android tests were run for the new tree.

- `unlock_talent` now inserts the cloud outbox entry within the same transaction as the local unlock and point spend; the shared enqueue helper preserves normal queue semantics. Injected queue insertion failure rolls all three back. Recalculation remains post-commit.
- Added an exhaustive candidate-only progression simulation and full existing 30-node effect table in `D08_BALANCE_ANALYSIS.md`; this does not alter any game balance and explicitly does not cover legacy/rebirth/cloud cases.
- Latest focused command `python3 -m unittest tests.test_d08_talent_atomic tests.test_m09b_rpg_server tests.test_sync_engine tests.test_d05_active_buffs tests.test_api_contract`: 58 passed.

## Local-only decision and implementation

The maintainer explicitly chose local talent progression, deferring Android synchronization. `talent_progress` preserves legacy balance, records a level high-water milestone, awards new points once, and resets earned points on confirmed class changes. New node costs are 1/2/3. Seven-day cooldown remains. User talent rows and `talent_points_spent` remain available; migration is additive. A full SQLite database backup should be made before upgrade; tracker-only exports do not carry talent progression.

The GET no longer pulls cloud talents; cloud talent application is blocked; existing pending/retry talent jobs remain in SQLite but are excluded from dispatch, and new unlocks are not queued. Do not replay old jobs automatically. The existing cloud profile may still publish class identity; desktop ignores incoming class for its linked local account, and Android may show divergent class/talents until a future platform reconciliation. Other cloud features are unchanged. No server migration or deployment.

Three level-3 boss damage buffs are strengthened; pre-existing affected users are recalculated at initialization. The existing high-water milestone before migration cannot be inferred if the current level is already below a historic peak. Derived buff recalculation follows commit, so process failure after commit can leave stale buffs until recalculation.

Automated evidence: 63 focused Python tests and 11 API/atomic tests passed, web typecheck, 42 core and 88 web tests, build and five selected gates passed. Full regression and visual checks remain separate. Native Qt, Windows packaged application, actual cloud and Android have not been verified.

## Latest verification and handoff

- Sequential full regression: 49 Python modules, 658 tests run, 36 skipped, zero failed modules. Typecheck and production build passed after the final web copy edit; web unit tests last ran before that copy-only edit (42 core, 88 web). Five selected gates passed after the final change. `test_m06_design_tokens` was updated to the generated 291-class inventory, and the desktop design-token inventory was regenerated; 19 tests pass.
- Headless Chromium, disposable real local API/database: English Warrior tree, reduced-motion context, keyboard unlock, 390 px width with no document overflow, and class-change cancellation/acceptance followed by Mage tree and zero points passed. The browser automation used Playwright programmatic API, not Playwright CLI. Browser theme coverage and Indonesian interactions were not verified.
- No native Qt UI, packaged Windows, live cloud, Android-device or real historical database verification. Full DB backup remains necessary. Request maintainer acceptance before D09.

## Maintainer confirmation

The maintainer confirmed D08 successful and requested D09. The environment and exact coverage of their acceptance were not specified; earlier native Qt, packaged Windows and cross-device verification limitations still apply.
