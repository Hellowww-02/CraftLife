# D04 follow-up — boss rewards, pet spin and realtime

Status: desktop local-first spin implemented and locally verified; cloud pet synchronization remains unresolved. The user confirmed realtime is working. Desktop only.

## Investigation and plan

- Local boss claims credit SQLite immediately but queue a server ledger claim asynchronously. Cloud-linked pet spin is decided against the server wallet, whereas the pet screen displays the local wallet. Investigate queued-claim ordering, idempotency, failure reporting and possible divergence before spending. Preserve server authority and never synthesize gold from a client balance. Test repeated rewards, offline/failure, idempotent retries, and a successful reward-to-spin sequence.
- D04 realtime reconnect was changed to reuse the primary access token and adds connection/join-state checks. Inspect the supported Supabase/realtime SDK implementations and exercise realistic join, disconnect, token refresh and recovery; diagnose concrete exceptions without logging credentials. Do not claim live validation without an authorized Supabase environment.
- Verify local-only behavior and existing shop/crafting, protect all data and avoid Android changes. Document tests, limitations and any required migrations before handoff.

## Implemented follow-up

- A local boss claim and its queued server claim remain in one SQLite transaction. Each new reward now has its own queue entity ID, rather than coalescing different victories against the same boss. Before a cloud-authoritative spin, pending/retry/failed boss claims are sent using their existing idempotency keys under the sync lock. If acknowledgement fails, the spin is not sent and the queued claim remains retryable. An unknown boss or non-success response is not silently marked done. A localized message explains the pending-credit situation.
- Earlier already-coalesced or incorrectly completed claims cannot safely be reconstructed automatically: the original idempotency keys or evidence may already be lost. Local balances can also differ from the server's authoritative base-reward calculation, including local multipliers; this change does not invent server credits or guarantee that previously earned local gold equals the cloud ledger.
- Realtime waits for the subscription callback indicating server join instead of assuming the return from `subscribe()` means the join has completed. This is important because realtime 2.0.0 returns before join acknowledgement. A recovered connection clears the prior realtime-unavailable status and triggers reconciliation. Existing primary-token use and reconnect retry remain.

## Verification and remaining limitations

- 74 focused Python tests passed, including simulated boss-credit-to-spin order, two rewards for the same boss, a lost acknowledgement/retry, pending network failure, old SDK-style asynchronous join, reconnect and existing pet/boss/session behavior. `npm run typecheck` passed; 42 core and 88 web tests passed. Six selected gates passed before the final no-success-response guard; the final focused tests cover that code path. `git diff --check` passed. SQLite resource warnings appeared in the focused suite.
- `realtime==2.0.0` SDK source was inspected locally; its subscribe method returns before the join callback. These tests use simulated connections, not a live Supabase project or real two-device traffic. Without actual project logs, the reported realtime error could also have a different cause, such as project configuration, RLS, network or SDK packaging. No real cloud credentials or user database were used.
- No new Supabase or SQLite schema migration, API endpoint, or environment variable. The new localized key is `db_boss_rewards_pending`. Cloud conflict/multipart/account-switch risks documented in D04 remain open. Android was not changed.

## Follow-up after user retest: local-first spin

The user reported realtime is working, but pet spin still reported insufficient gold after a local guild boss reward. The confirmed architecture explains the discrepancy: desktop shop and crafting spend local SQLite gold, while the previous desktop spin path spent the separate server ledger balance. The maintainer selected local-first behavior.

Desktop `/api/pets/spin` now executes the local spin path even when linked to cloud. SQLite serializes the balance check, deduction, pet award and pity update so simultaneous spins cannot spend the same balance. The strict multi-tenant server path retains the existing cloud-authoritative spin RPC. The desktop spin screen explicitly warns that local spin results and pity are **not synced to the cloud or other devices**. Server-authoritative spin history, cloud wallet accounting and server anti-manipulation protection do not apply to new desktop local spins; no automatic second cloud roll is attempted because it would produce a different pet or a second charge. Safe cross-device pet synchronization remains unfinished. No old historical credit was fabricated or repaired.

Verification: a real local HTTP API test claims a boss reward for a linked account and spins with that gold while cloud spin is prohibited; another test checks concurrent spins with only one spin worth of gold. The focused suite ran 59 tests successfully; 6 gates passed, web typecheck and 42 core + 88 web tests passed. SQLite ResourceWarnings occurred. No real Supabase or actual user-data test was performed; this change needs user validation before declaring the reported issue resolved. No SQLite or Supabase migration was added. Android was not modified.
