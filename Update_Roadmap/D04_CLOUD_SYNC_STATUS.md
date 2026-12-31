# D04 — Cloud session, realtime and conflicts: limited handoff

Date: 2026-12-02. The maintainer accepted a limited handoff of the available work. The original D04 acceptance criteria are **not fully met**; no production cloud was accessed. This is not a release-readiness or data-safety claim.

## Observed code paths and risks

- Cloud login (`cloud_api.py` → `CloudService.sign_in`/`link_local_account`) writes the local account link before it attempts to store a refresh token. Importing `keyring` is treated as proof that secure credential storage works; missing token, unavailable/insecure backend and exceptions can leave misleading state. `restore_session` reads keyring outside its exception handler and does not verify that the returned cloud user matches the local account link. SDK refresh-token rotation beyond the initial restore is not demonstrably persisted.
- The singleton cloud service stores one authenticated account. Some legacy Qt call sites use `cloud.authenticated or cloud.restore_session(uid)` without ensuring that the authenticated account belongs to `uid`. `public_status` reports authenticated/link based on a singleton flag and a link row, not a verified account match. Cross-account behavior needs explicit checks before modifying sync.
- `start_desktop_cloud_loop` sets `_bg_user_id` before checking whether the current thread belongs to that ID, so switching users while a loop runs returns early. A shared event is set then immediately cleared without joining an old loop. Sign-out does not stop the desktop loop; repeated retries and token-deletion failure need explicit handling.
- `subscribe_social_realtime` captures access/refresh tokens once before its reconnect loop, so later reconnects can use stale rotated tokens. The periodic loop catches exceptions without surfacing them, and reconnect behavior has not been proven against Supabase.
- Personal snapshot pull distinguishes some ordinary changes from divergence and keeps local backups, but `use_cloud` applies a stored payload without first revalidating the current remote revision; multipart push retries a conflicting part against the new remote revision without proving that concurrent user edits are safe. Channel B currently records auto-resolved field conflicts; its behavior does not yet satisfy the user's collection/snapshot-level explicit choice for genuine concurrent conflicts. Snapshot import merges by UUID rather than performing an unconditional whole-dataset replacement, so UI consequences and conflict semantics must not be described inaccurately.
- `learning_sources` remain outside the current cloud snapshot and row sync tables. Changing export/sync coverage must preserve old snapshots/clients and is a separate migration design issue, not assumed solved by D02.

## Planned sequence before implementation

1. Add isolated tests for credential backend failure, login/restore/rotation/logout, wrong local/cloud-account pairing and background loop user switching. No real passwords or user databases.
2. Implement secure credential persistence and clear user-visible fallback/status; ensure failed keyring operations cannot leave a silently linked but non-restorable account. Preserve local-first use and never fall back to plaintext.
3. Model sync at the collection/snapshot level using explicit base revision/hash and immutable backups; account for multipart manifests, changes during user choice, channels A/B and tombstones. Add two-device/mock race tests before changing destructive paths. Keep unrelated safe queues working.
4. Rework realtime reconnect to use current credentials, re-establish subscriptions and reconcile after reconnect; report online/offline/pending/error truthfully and validate with controlled tests.
5. Review Desktop/Android shared contracts without altering Android; document optional server migrations if required and test compatibility. Real Supabase/two-device and Windows keyring validation require an authorized environment and must be reported separately.

## Status

Partial session-identity work implemented, not the full D04: restore checks the returned cloud user ID against the local link; keyring read/rotation errors are caught without exposing exception text; API status no longer reports another account's singleton session as linked; legacy Qt call sites now use the same account-aware sync check. Three bilingual diagnostic keys were added. No endpoint, environment variable, SQLite schema or Supabase migration was added.

## Verification of this partial change

- `python3 -m unittest tests.test_d04_cloud_session -v`: seven isolated mock/SQLite tests pass for matching and mismatched identities, refresh rotation, secure-store read/write failures, redaction, sync identity and public status. No actual OS keyring, Supabase account, token or user's database was used.
- Combined session/cloud backup/quota/storage/social/sync/API tests: 127 run, passed; SQLite ResourceWarnings observed. Six selected i18n/API/routes/sync/smoke/no-secret gates passed; i18n was rerun after the three new keys and passed with 4,779 keys per language.
- Typecheck and web build passed; frontend tests core 42 and web 88 passed. Android was not changed.

## Still required before D04 completion

The keyring backend is not yet proven secure or reliably persistent. Login/link atomicity, SDK-wide token rotation, logout/revocation, background user switching, realtime reconnection, first-link handling, row and multipart conflict decisions, race validation, backups and user-facing conflict consequences remain unresolved. The current session check does not prove safety if another thread changes the singleton account mid-operation. Live Supabase/two-device and target-OS keyring tests remain unperformed. Do not claim persistent login, reliable realtime, safe conflict resolution or D04 completion yet.

## Subsequent work — still in progress

- Added OS-protected keyring backend checks, explicit persistence status, refresh-token rotation handling, and a signed-out restore guard. Background loops now use per-loop stop events; realtime reconnect reuses the primary client's current access token and triggers reconciliation.
- Added conservative preliminary conflict guards: while a personal snapshot conflict or incomplete multipart snapshot is observed, personal snapshot queue processing and Channel B are paused. A conflict choice rechecks the remote and local snapshot; multipart revision conflicts no longer automatically retry against the latest revision. These guards are **not a complete conflict solution**.
- Latest focused run: 46 tests passed (`tests.test_d04_cloud_session`, `tests.test_d04_realtime`, `tests.test_sync_conflict`, `tests.test_sync_engine`, and `tests.test_m11_snapshot_parts`); SQLite resource warnings were observed. `py_compile` and `git diff --check` passed. Broader gates and web checks have not been rerun after the latest changes.
- Outstanding: safe atomic multipart publication and concurrent two-device conflict handling, Channel B coverage, actual collection/snapshot choice semantics (current import merges rather than replaces), UI stale-choice identity, pending-queue reconciliation, account-switch/logout in-flight races, and status/error truthfulness. These need implementation and race-focused tests before D04 can be considered complete.
- No live Supabase, real two-device, or Windows protected-keyring verification has been performed. Changes remain uncommitted; Android was not modified. Do not release or describe D04 as complete on this evidence.

## Additional conflict-safety iteration

- The web conflict request includes the revision and local snapshot hash shown to the user. The service rejects stale choices and checks the remote content hash as well as revision after a fresh fetch. A pending keep-local decision returns to conflict if either side changes before publication. These checks narrow races but are not an atomic server-side compare-and-swap for the complete multi-part snapshot, nor do they protect the Qt choice against an old displayed decision.
- Corrected the cloud-choice confirmation: the current implementation merges rather than replaces the tracker. The wording no longer claims replacement.
- Added `tests/test_d04_conflict_guards.py` with six simulated stale-choice, recheck, queue-pause and pending-choice cases. The latest combined focused run passed 52 tests; `npm run typecheck` and `npm test` passed (42 core and 88 web tests). No real cloud or multi-device test was run. The outstanding issues above remain blockers, including multipart updates now stopping safely on stale part revisions rather than resolving them automatically.

## Current-revision and desktop conflict checks

- Fixed an important stale-read bug: snapshot history contains archived *previous* revisions, so it cannot determine whether the current snapshot changed. The optimized check now reads metadata from the current snapshot table. Multipart snapshots always use a full read because data parts may have changed while the manifest remains unchanged. Unexpected revision regression or same-revision content change is treated conservatively as a conflict.
- Qt now passes the displayed conflict revision/hash to the resolver and does not claim a signed-out or mismatched singleton account is linked.
- Verification: `python3 -m unittest tests.test_m05_cloud_quota tests.test_d04_conflict_guards tests.test_d04_cloud_session tests.test_d04_realtime tests.test_sync_conflict tests.test_sync_engine tests.test_m11_snapshot_parts` — 87 passed. `python3 -m py_compile MainPyQt6.py sync_service.py cloud_service.py cloud_api.py database.py` and `git diff --check` pass. Tests simulate the cloud; they do not establish multi-device correctness.
- D04 remains blocked by atomic publication and recovery of multipart snapshots, complete conflict-choice semantics and safe Channel B synchronization, and in-flight account switching. No new Supabase or SQLite migration was added. There is still no real-cloud or target-OS validation.

## Limited handoff accepted by maintainer

The current work is handed off as-is, without claiming the original D04 is complete. The unresolved multipart publication, genuine collection/snapshot choice semantics, Channel B and account concurrency issues remain release blockers for safe cloud synchronization. Multipart sync may stall; some concurrent changes may not prompt correctly. Preserve independent local backups and do not rely on this build for important cloud data until these issues are fixed. The Android repository was not modified.

Final local verification for this handoff: seven selected gates passed (Python syntax, i18n, API, API routes, sync, smoke, no-secrets), and `npm run build` passed; prior focused tests were 87 passed, web tests 42 core + 88 web, and typecheck passed. No full regression was rerun for this handoff, and no live cloud, real two-device, Windows keyring, PostgreSQL migration, or Windows package test was performed. Logs: `/home/user/craftlife-work/d04-limited-gates.log`, `/home/user/craftlife-work/d04-limited-build.log`, `/home/user/craftlife-work/d04-current-tests.log` and `/home/user/craftlife-work/d04-current-web-tests.log`.
