# D03 — Guild boss rewards and feature inventory

Date: 2026-12-02. D02 was confirmed successful by the maintainer. D03 is implemented and locally verified; this is not a v2.0.1 release.

## Root cause and behavior

The Guild web view used to open the unclaimed-rewards dialog after every data refresh; actions invoked the same refresh. Its generic `post()` swallowed failures while the claim handler removed the reward regardless of success.

- The first successful reward check per account and browser-tab session may auto-open the dialog if rewards already exist. An initially empty check consumes that one automatic opportunity. Later rewards, action refreshes, navigation/remount, and reload show a non-blocking count/button, not a new popup. Separate accounts have separate session keys. If session storage is unavailable, an in-memory fallback applies until the page reloads.
- All pending rewards remain manually viewable and claimable, including after the user leaves a guild. Failed/rejected/network-error claims remain visible and report a bilingual error; an in-flight claim button is disabled, and outdated responses or account changes cannot overwrite current state.
- Local SQLite reward claim and XP/gold/buffs/level/achievement/guild side effects and cloud queue insertion are committed in a single `BEGIN IMMEDIATE` transaction. Concurrent same-reward claims serialize; a failed award or exception rolls back the claim and local writes. Existing XP/gold calculation and cloud payload are retained. The legacy Qt Guild UI remains inline and also exposes pending rewards in the no-guild state.
- No schema migration, new endpoint or environment variable. One i18n key: `d03_reward_claim_failed` (Indonesian and English).

## Guild feature inventory for D10

- No guild: create, request to join, accept/reject invitations; admin restriction.
- Joined: header, description editing, leave/delete, level/XP and buff overview, class skill.
- Members: leader/member cards, friend invitations, kick, leadership transfer, incoming requests/invitations and leader handover.
- Boss: tier/catalog/custom bosses, summon and team selection, arena HP, attack/block/ultimate/class skill, heal, combat log/animations, rewards and claim.
- Guild chat: open/close, send, polling, leader clear. Qt also contains online/local Guild mode and inline pending rewards.

## Verification

- Eight focused DB tests passed: owner check, successful and duplicate claim, two concurrent claim threads, unsuccessful award, rollback after partial write, nested rollback, queue failure, successful local cloud-queue insertion, and level-up/active XP buff behavior.
- Five frontend session tests passed for first prompt, refresh/remount, empty first check, account isolation, browser reload/session storage, and storage failure fallback. Entire frontend suite: 42 core + 88 web passed; typecheck and Vite production build passed.
- Playwright Chromium, disposable database: initial pending reward opened once; after dismissal, invoking Guild skill showed only the pending button. Leaving/re-entering Guild and browser reload did not reopen it. Simulated rejected claim remained visible and showed its error; a subsequent real claim succeeded. Added a second reward in the fixture, removed Guild membership, and verified the non-blocking button and claim still worked. The browser console showed an unrelated existing MusicPlayer empty-audio error.
- Regression split across 37 isolated Python modules: 588 tests run, 36 skipped, zero failing modules. Real legacy DB fixtures, PostgreSQL and other environment-specific tests remain skipped. Eleven selected i18n, database, legacy, API, routes, sync, smoke, cleanup, version, design and no-secrets gates passed; the legacy gate includes four skipped fixture tests. SQLite ResourceWarnings were observed.
- Main web JS SHA-256 `10a611c22fbd8e0e5a605857d8cd34edf566384b11550e0aef78d0856d546810` (development build, not a release artifact).

## Release-level limitations

No Windows/PyInstaller package, actual Supabase/cloud production, simultaneous cross-device claim, native Qt interactive Guild UI, or user legacy database has been verified in this phase. Five frontend tests exercise session state, not every possible network timing or account-switch UI path. Cloud conflict/realtime and final Guild redesign remain their own roadmap phases. Android was not changed. No release or tag was created.
