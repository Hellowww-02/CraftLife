# CraftLife Desktop v2.0.1 — Planning Roadmap

Status: **Draft for maintainer decisions; implementation not started.**
Date: 2026-12-02. Initial code analysis: Desktop commit `496ca01`; checkout subsequently fast-forwarded to `42e05be` (root-level Markdown cleanup only). Android reference: `cfd160d`.

## 1. Scope and safeguards

The maintainer requested the 12 areas below for **Desktop only**, targeting v2.0.1. Android is a read-only compatibility reference, not an implementation target. Shared desktop API, cloud services and Supabase rules may nonetheless affect Android: assess old contracts and server authority before changes, preserve backward compatibility, and report any incompatibility or required external deployment before proceeding. Never change or release Android as part of this effort.

Preserve existing features and working game systems except for explicitly requested modifications. Do not discard user data. Local SQLite remains usable without Supabase. No real database, credentials, environment file, build or release artifact is overwritten. UI text is bilingual (Indonesian and English). All UI changes preserve the current theme/SignatureKit identity, focus, accessibility, settings for decorative motion and reduced-motion preferences. The goal is a distinctive redesign, not removal of actions.

The maintainer says root-level Markdown files other than `README.md` are obsolete and should be ignored; do not use, update or delete them unless explicitly requested. At initial planning, active rules referenced v1.7.4 and source version anchors were 2.0.0. The current desktop candidate anchors are 2.0.1 and the active versioning rules have been revised for the maintainer-approved patch target. Avoid rewriting historical evidence as though past facts changed; update current guidance and add clearly dated amendments or a new roadmap where appropriate.

## 2. Verified starting points (historical pre-implementation baseline)

- Profile security selection sends numeric option values in `web/src/components/views/ProfileView.tsx`; the PyQt recovery dialog displays the stored value in `MainPyQt6.py`, while the web `LoginView.tsx` currently displays an answer field but does not fetch the stored question. `database.py:set_security_question` and `verify_security_answer` lowercase and strip answers. The legacy hash cannot reveal original letter case.
- Notes → Learning currently calls `editorPlainText().trim()` and submits a `text` source in `NotesView.tsx`; this demonstrably discards rich layout before transport. Current unsaved editor content, attachments, links, images, formatting and source/AI extraction require separate analysis.
- `GuildView.tsx` increments `tick` after `post`, and the effect keyed by `tick` calls `guildRewards` and automatically opens the reward dialog whenever the returned list is nonempty. The code establishes a plausible repeat-popup path; runtime verification is still required.
- `cloud_service.py` stores refresh tokens in system keyring when available; `sync_service.py` contains restore, realtime, queues, snapshots and explicit keep-local/use-cloud conflict flows. Their existence does not prove correct end-to-end behavior. There are distinct snapshot, row-sync, append-only and server-authoritative flows, so investigate each rather than equating every difference with a conflict.
- `database.py:get_active_buffs_structured` already supplies a list; `Navbar.tsx` renders it. The current active pet query returns one active pet and its catalog bonus string; actual equipment, pet, skill, class, talent, guild and aggregate effects must be audited before asserting completeness. Format only presentation to maximum three fractional digits; do not alter underlying game precision.
- Calendar currently stores one text note per date (`CalendarView.tsx`, `life_api.py`); existing reminders support scheduled times. A multi-item agenda must coexist with legacy text and use existing reminder behavior where safe.
- `EnchantForge.tsx` already draws filled/empty stars from current enchant level, but the level needs an explicit accessible label and correct refresh after action. The preview currently prints raw buff identifiers and duplicates formula/constants. Verify authoritative backend calculation before replacing display data.
- Talents currently have five classes, three tiers and six entries per class, one point per five hero levels and one point per unlock. `change_class` enforces a seven-day cooldown but does not reset talents in the inspected function. Cloud talent unlock validation exists; the change must account for it. `CLASS_SKILLS` includes five classes; healer's description says 20 HP while the implementation heals 30, and healer currently has no class passive.
- `Rules/OPERATOR_RELEASE.md` is a combined desktop/Android runbook; current release instructions must clearly distinguish a desktop-only v2.0.1 release from unchanged Android v2.0.0. Desktop cloud config consumes `SUPABASE_URL`, publishable/anon-key aliases, `CRAFTLIFE_CLOUD_ENABLED`, and `CRAFTLIFE_SYNC_INTERVAL_SECONDS`; inventory other env consumers before creating an example. Never copy actual secrets.
- Android `.env` is tracked. Its contents were not audited; if secrets were exposed, rotation and history remediation require owner action and separate authorization. A desktop `.env.example` cannot remove historical exposure.

## 3. Work packages and acceptance criteria

### D00 — Baseline, reproduction and compatibility map
1. Capture the current UI and feature inventory, API contracts, existing schema, class balance, theme behavior and current release anchors. Reproduce each reported issue using isolated fixture data; distinguish observed facts from hypotheses.
2. Run available mandatory baseline gates. Record skips, dependency needs and warnings. Verify packaging and cloud configuration without exposing values. Survey every relevant current rules/design/roadmap document; historical PDFs are evidence, not editable instructions.
3. Create a cross-client compatibility matrix for any shared cloud, snapshot, economic event, RLS/RPC or API contract touched. No external deployment without explicit authorization.

### D01 — Security questions and account recovery
- Render the user's actual selected question in web and PyQt recovery. Support numeric IDs already stored and older literal-text values; localize ID mappings without exposing the answer or hash. New input validates supported IDs and maps consistently.
- New/updated answers use case-sensitive and character-sensitive verification with explicitly specified whitespace policy. Mask input by default; provide accessible reveal and use password-quality salted hashing.
- Existing lowercase hashes cannot be made case-sensitive retroactively. Choose a migration policy with the maintainer: require setting a new answer, or offer temporary legacy recovery then require a new answer. Never silently claim legacy answers are case-sensitive. Preserve backup-code recovery, rate limiting and safe responses; assess account enumeration, remote versus local exposure, and avoid new security regressions.
- Test literal/numeric legacy question values, both languages, incorrect case/characters, legacy upgrade, backup codes and reset failure propagation.

### D02 — Notes → Learning without visual loss (implemented; release validation pending)
- Inspect full save/transfer/render/export/AI extraction and attachment lifecycle. Preserve a sanitized rich source plus a separate meaningful text representation for search/AI as appropriate. Never execute untrusted note HTML or leak local paths; preserve safe formatting, links, code/math, tables, line breaks and supported image attachments. Explicitly document limitations for unsupported embeds.
- Transfer the currently visible editor state, including unsaved changes, without losing the original; success only after the server confirms. Existing text sources remain readable. Cover edit/transfer/reopen, languages, attachments, offline/errors and malicious markup with regression and visual tests.

### D03 — Reward prompt and Guild feature inventory (implemented; release validation pending)
- Decouple refresh from notification; propose auto-open at most once on entering Guild per session, with a persistent non-blocking indicator and manual claim access. New rewards remain visible without repeated modal interruptions. Confirm exact dismissal lifecycle in implementation if necessary.
- Test claim, close, boss completion, multiple rewards and unrelated Guild actions; no duplicate claims, no hidden rewards, no loss of existing capabilities. Inventory all current states/actions for redesign regression.

### D04 — Cloud session, conflicts and realtime (limited handoff; not fully satisfied)
- The maintainer accepted a limited handoff. Session/realtime hardening and preliminary snapshot guards are implemented; see `D04_CLOUD_SYNC_STATUS.md` for exact test evidence. Full snapshot-choice semantics, safe multipart publication, Channel B concurrency and account-switch race safety remain open. Do not describe sync as conflict-safe or release it for important cloud data without resolving these risks and completing live validation.
- Diagnose actual startup linking, session refresh/token rotation, keyring backend failure, sign-out/revocation, network recovery and refresh failure. Never store plaintext cloud passwords; use OS-protected credentials, fail safely and show actionable status when unavailable.
- Trace first link, existing cloud/local data, offline queues, ordering, reconnection, duplicate delivery and all sync channels. Distinguish normal one-sided changes from true concurrent conflicts using revision/base state; do not prompt on every ordinary difference. No automatic destructive overwrite of divergent local changes.
- Present clear keep-local/use-cloud alternatives with timestamps, consequences and recoverable backups. Pausing a conflict must not prevent safe unrelated operations. Avoid stale choices/races through revision validation; preserve tombstones, deduplication, multi-part snapshot integrity and per-account isolation.
- Realtime means best-effort while online; reconnect, reconcile and expose honest offline/pending/error states. Test concurrent two-device edits, initial link, both choice paths, race during resolution, reconnect, token expiry, unavailable keyring, outages and large partial snapshots. Run mock/isolated integration locally; a real Supabase and two-device run needs authorized credentials/environment and must be reported separately. Assess Android compatibility and optional Supabase migrations before release.

### D05 — Complete active buff display and numeric precision (maintainer confirmed successful)
- Derive a structured source-aware inventory from authoritative effects: equipment, active pet name/level and actually applied bonuses, class, talent, temporary skills, guild and any other active source. Distinguish aggregate totals from individual contributors to avoid implying duplicate application. Include zero/empty/long-list states and accessible details on narrow windows.
- Centralize display formatting, at most three decimal places, trim optional trailing zeroes, locale-aware, no `-0` or floating-point artifacts; preserve unit and semantics. Do not round internal calculations or persisted values just for appearance. Verify all relevant buff displays across Desktop and translations; source totals and calculations agree.

### D06 — Calendar agenda, text and optional reminders (maintainer confirmed successful)
- Preserve existing daily text notes exactly. Add independent dated agenda items with title/text, checkbox state and optional local time; define order, edit/delete behavior and validations. Design additive SQLite schema/migrations with fresh, legacy, twice-run and backup/restore tests. Audit sync inclusion and older-client compatibility before deciding format.
- Optionally connect each item to the existing reminder subsystem using stable ownership/reference for update/delete and idempotence. Specify timezone, past times, completion, missed notifications and behavior while the application is closed; do not claim OS delivery when no scheduler exists. Test date boundaries, DST/timezone changes, restart, save retry and duplicate prevention.

### D07 — Forge presentation (maintainer confirmed successful)
- Prominently show actual level, filled and unfilled stars, maximum, cost and result, synced to backend state and accessible to assistive technology. Localize every buff label/unit rather than showing raw identifiers; ensure next values do not suggest a delta when they represent totals. Base previews on authoritative formulas, use at most three display decimals.
- Make the center forge stage visually stronger while keeping equipment selection, preview and all interactions. Test level 0 through maximum, failed and successful actions, reduced motion and multiple themes.

### D08 — Class-specific talent tree and progression (maintainer confirmed successful)
- Design graph nodes/edges, class identity, tier prerequisites, readable costs/levels/states, keyboard navigation, scaling and constrained viewports. Deeper tiers cost more and have stronger, role-relevant benefits, backed by explicit balance tables rather than placeholders.
- Specify acquisition cadence, tier costs, available points, unlock atomicity, class changes and treatment of pre-existing talents before coding. On class change warn and confirm the requested forfeiture/reset; preserve the existing seven-day cooldown unless separately authorized. Protect against double spending, restore/resync of obsolete nodes and switching class to farm points. Balance must cover existing users and high levels, with deterministic simulations and migration fixtures.
- Server validation and economy reconciliation may require optional Supabase changes; validate shared Android contracts and old clients without modifying Android. Do not send schema or rule changes to a live project without permission.

### D09 — Hero active and passive skills (maintainer confirmed successful)
- Produce a per-class design and balance table including boss impact, existing non-boss benefits, cost, duration, stacking, cooldown if any, target, counterplay and edge cases. Warrior, Mage, Archer, Healer and Rogue all need distinct useful active and passive identities. Correct descriptions to match behavior, including existing healer discrepancy.
- Extend rather than silently remove existing non-boss effects. Apply authoritative logic, atomic MP/state changes, HP/MP caps, skill expiration, class switching and retries; update API descriptions and translations. Simulate damage, survival, XP/gold and stacking across representative levels and class matchups. Test solo/guild boss parity, offline use and cloud/server consistency.

### D10 — Guild visual redesign (implemented; maintainer proceeded to D11)
- Use a separately generated visual reference for major views, then inspect hierarchy and translate into the established component/style system. Inventory existing no-guild, guild, leader/member, invites, roster, chat, boss selection, teams, combat, custom bosses, skills, rewards and errors before implementation.
- Rebuild the look and information architecture substantially without removing or reducing behavior. Test every inventory action and role, responsive desktop sizes, languages, 12 themes, visible focus, keyboard use, long data, loading/error/empty states and reduced motion. Playwright CLI for browser workflows/screenshots where available, plus PyQt WebEngine smoke on a suitable desktop machine.

### D11 — Environment example (implemented; maintainer proceeded to D11b)
- Inventory actual Desktop variables across configuration, API, scripts and deployment; produce `.env.example` with safe blank/placeholders and accurate optional defaults, clear separation of Desktop publishable keys and server-only secrets. Confirm `.env` remains ignored, no actual secret copied, and offline mode works. Document setup and use outside release bundles as appropriate.

### D11b — Built-in public cloud configuration (previous Windows no-.env build confirmed; final candidate verification pending)
- Separate public Supabase project configuration from secrets; support explicitly opted-in desktop bundles without `.env` and preserve local/offline use. Real project setup, server policy review and Windows/cloud package verification remain required; D04 limitations persist.

### D12 — Verification, documentation and Desktop release preparation (candidate prepared; release verification pending)
- Update root `README.md`, `updater.py` changelog, the active rules in `Update_Rules/UPDATE_RULES.md`, and current design/operational guidance. Place new release notes and other Markdown in the appropriate existing documentation folders, not the root. Ignore obsolete root-level Markdown other than `README.md`; do not delete it without explicit instruction. Update only affected current guidance in `Rules/`, `Update_Rules/` and `Update_Roadmap/`; retain historical evidence with dated corrections, not fabricated retroactive results. Record SQLite and optional Supabase migrations, backups, version compatibility and operator steps.
- Align Desktop version anchors to 2.0.1 at release close. Android remains 2.0.0; inspect shared version-anchor tests and document compatibility instead of bumping Android. Never force-move a public tag or publish without explicit approval. Git commit/tag and artifact packaging only when authorized and verified.

## 4. Proposed sequencing

1. D00 → D01, D02, D03 (reproduce and protect data; independent features).
2. D04 → D06, with D05/D07 in parallel after baseline. D03 precedes D10.
3. Balance and migration design for D08 + D09 together; implement backend and compatibility before the graphical tree and final Guild redesign.
4. D10, then D11/D12, full cross-feature regression and release readiness. Stages may be re-ordered when dependency analysis supports it; no release-complete claim until all applicable gates pass.

## 5. Maintainer decisions (2026-12-02)

1. **Legacy security answers:** allow existing case-insensitive verification during a temporary transition, then require the user to set a new case-sensitive answer. Do not claim the legacy hash is case-sensitive or retain legacy fallback after the new answer is set. Specify safe transition and backup-code recovery before implementation.
2. **Class changes:** unlocked talents and all earned/unspent points are forfeited; new points accrue through level progress after switching, with no point farming by repeatedly switching class. Proposed safe migration: preserve existing users' current talents and points when upgrading to v2.0.1 until they explicitly change class; warn and obtain confirmation before forfeiture. Final progression formula and handling of level decreases/rebirth remain design work.
3. **Reminders with the app closed:** required. Design a genuine OS-supported scheduling mechanism or explicitly described background component, not just an in-app timer or a tray window that is called closed. Cover permissions, disabled/background process behavior, deletion/rescheduling, reboot, timezone changes, duplicate notifications and missed events. Validate on the target desktop operating systems; supported platforms and limitations must be stated honestly. Do not silently fall back to app-open-only reminders.
4. **Cloud conflicts:** ask for a choice per affected collection/snapshot when genuine concurrent divergence exists, with readable consequences and a recoverable backup. Normal one-sided edits sync without a prompt. Server-authoritative economy must not be blindly overwritten as an ordinary local snapshot; scope and compatibility require a separate technical audit.

These choices authorize planning; they do not authorize a live cloud deployment or a release.

## 6. Verification and evidence plan

- Per feature: focused unit/API/UI tests, ID/en checks, regression and evidence of exact commands/results. SQL migrations are optional for local-only use; any added SQLite migration is automatic, non-destructive and idempotent. Test fresh/legacy/twice, backups, rollback and integrity.
- Full release gates: Python syntax, web/core types/build/tests, i18n export and key parity, live API and smoke, sync/concurrency, SQLite and legacy, design tokens, full regression and no-secrets audit. Run local Postgres/pgTAP if available; otherwise mark blocked. Validate Windows packaging, keyring and PyQt WebEngine on a suitable target; no successful build/hash claim without an actual build. Android compatibility is assessed read-only.
- UI/UX: Vercel web guideline review, image-to-code reference workflow for major visual work, UI/UX Pro Max queries adapted to established CraftLife themes, Make Interfaces Feel Better for typography/motion/interactions, and Playwright CLI screenshots/interaction checks. No claim of installed skill or completed visual review without actual execution.
- Reporting for every implementation update: concrete i18n keys, complete absolute-path trees and numbered file paths, exact routes/variables/commands, user-facing outcomes, SQLite/Supabase migrations; consolidated report on phase close. Maintain `README.md`, `updater.py` and release notes as required by rules, while reporting any verification blocked by environment.

## 7. Planning evidence (not release verification)

- `python3 -m unittest tests.test_sync_conflict tests.test_sync_engine`: **24 passed** on 2026-12-02; Python emitted SQLite `ResourceWarning` messages.
- `python3 -m unittest tests.test_database_schema tests.test_database_legacy`: **35 run, 4 skipped, remaining passed**; SQLite `ResourceWarning` messages emitted. Skip reasons must be examined before using these as release evidence.
- Node `v20.20.2`, npm `10.8.2`, Python `3.13.18`. Root and web `node_modules` absent at planning time; no frontend build, full regression, live cloud, Playwright UI, desktop GUI, Supabase deployment or release packaging was performed.
- The prior skill reference checkout was made sparse to keep workspace snapshots within limits. Excluded generated directories such as `dist` and `node_modules` may need rebuilding or reinstalling between sessions. Desktop `packages/craftlife-core/dist` contains tracked generated outputs, but snapshot exclusion still applies; restore/rebuild and verify them before use.
