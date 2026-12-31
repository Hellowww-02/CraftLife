# D06 — Calendar agenda, text and closed-app reminders

Status: agenda implementation and simulated tests completed; native Windows and user acceptance remain open. Scope: Desktop only. D05 was confirmed successful by the maintainer.

Maintainer decisions: agenda remains local to desktop for now; cross-device synchronization is deferred. A Windows scheduled background component is authorized, provided users can control and remove it.

## Existing implementation and constraints

- Daily calendar text is stored in `calendar_notes` with one row per user/date. Both Qt and React currently edit that existing note; it must not be repurposed, overwritten by agenda operations, or silently migrated into a different format.
- `reminders` uses local naïve datetimes, `triggered`, recurrence fields and `source_ref`. Qt checks due reminders while running and displays its alert; React polls the API while its UI is running. Neither is evidence of delivery with the application fully closed.
- The release README identifies Windows 10+ x64 as the supported packaged desktop; Linux/macOS are not packaged release targets. The development sandbox is Linux and cannot establish that Windows notifications, scheduled tasks, sleep/wake, permissions or packaged startup work on a real Windows desktop.
- `calendar_notes` and `reminders` participate in tracker exports and personal snapshots. Snapshot import clears and restores included tables. The current D04 handoff explicitly has unresolved conflict and multipart limitations. Android has separate older sync code; no compatibility is assumed and Android must not be changed.
- Existing backup/restore and snapshot code need careful testing before a new table is added. In particular, an older client may ignore unknown tables and upload a snapshot without them; mixing new agenda data into the current `tracker_v1` without a compatibility strategy risks loss. The maintainer chose local-only agenda for now. It requires explicit user-visible disclosure and a tested backup/restore strategy; no cross-device synchronization is promised.

## Planned work before release

1. Preserve `calendar_notes` unchanged. Define an additive, idempotent agenda schema with stable item identity, date, title, optional text, completion, local time, reminder association and deterministic ordering; validate each field server-side. Add atomic user-scoped CRUD and idempotent create/update/delete tests. Ensure user backups preserve agenda data without making old snapshot restore delete it.
2. Define ownership and reconciliation of linked reminders, including same-transaction creation/edit/delete, cancellation on completion, retry and stale scheduler jobs. Do not interfere with standalone existing reminders or their sound/recurrence semantics.
3. Design a genuine Windows closed-app scheduling and notification component compatible with the packaged onedir executable, standard user permissions and a logged-in interactive session. Make installation/status/failure visible and provide cleanup and startup/reboot behavior. Define missed-event behavior and prevent duplicate notifications when the UI and background worker run together; make no delivery guarantee while the machine is off, asleep or notifications are blocked.
4. Specify local wall-time semantics, timezone changes and DST gaps/ambiguities. Test through injected clocks and platform adapters; explicitly verify target Windows behavior in a real session before declaring closed-app delivery complete.
5. Add calendar agenda UI without replacing the 12-month calendar or note editor, preserve accessibility and existing features, bilingual strings, keyboard use, narrow views and clear error states. Cover fresh/legacy/repeated migrations, backup/restore, sync compatibility, time boundaries, user isolation, restart and concurrency. Run regression and desktop acceptance.

## Open risks / decisions

- Actual Windows scheduling, toast presentation and packaging need real Windows validation; no such machine has been supplied in this environment. Until tested, do not claim D06 complete.
- The safe treatment of agenda data across tracker exports, imports, cloud snapshots and older Android/desktop clients is not finalized. A compatibility failure must not silently discard agenda entries. The prior pet-spin local-only decision applies to pets, not automatically to calendar data.
- A background scheduler that starts automatically changes OS startup configuration. Its user-facing consent, disable/uninstall behavior and permissions must be specified and tested.

## Foundation increment

- Added an idempotent `calendar_agenda_items` table and user/date index. It is deliberately independent from `calendar_notes` and excluded from `EXPORT_TABLES` and `tracker_v1`; no CRUD, UI, linked reminders or OS scheduler is implemented yet.
- A full database file backup includes SQLite tables, but portable tracker export/import does **not** yet include agenda items. Restore behavior and local backup strategy are not validated for this new table. Do not use this foundation as a finished feature.
- Two isolated schema tests passed: a second initialization retained a note and an agenda row, and the local table was absent from the cloud tracker snapshot. A 51-test run covering schema, database schema, cloud backup and D05 passed. `py_compile` and `git diff --check` passed. No real legacy database, Windows scheduler, GUI, portable agenda backup, or end-to-end notification was tested.

## Follow-up backend increment (D06 remains incomplete)

- Added user-scoped, validated local list/upsert/delete functions. UUID IDs make repeated saves and deletes idempotent; timed items sort before untimed items. Existing daily notes remain separate. These functions are not wired into the API or UI and do not create or schedule reminders.
- Added tests for retry, account isolation, validation, ordering and inclusion in a full SQLite backup. A combined 53-test run passed (`/home/user/craftlife-work/d06-foundation-final.log`). This does not test restoring the backup, portable tracker export, Windows scheduling, timezone transitions, GUI or a complete reminder.
- Next: add safe API/UI, backup/restore policy, reliable Windows scheduler integration and end-to-end tests. No claim of D06 completion or closed-app notification is justified yet.

## Implemented agenda and verification

- React and Qt calendar dialogs expose independent local agenda entries, including editing, completion, deletion, optional local time and optional notification. React marks dates with agenda entries. Existing calendar notes are not converted. Local tracker export/import includes a separate optional agenda section; old exports without the section preserve existing agenda, while cloud `tracker_v1` excludes it. Full SQLite backup also contains the table.
- Windows desktop (source and packaged) has an explicit opt-in Task Scheduler job, running the application in worker mode every minute for the signed-in OS user; removal ends and deletes the task. A per-user Start-menu shortcut is assigned an AppUserModelID and the worker sends WinRT toast notifications. Failures retry; agenda items expire at the 24-hour late limit. Schedule is local wall time, follows the machine's current timezone, fires after a spring-forward gap when possible and at most once across a repeated autumn hour. Sleep/offline, notification settings, or OS restrictions can prevent delivery. Scheduling status indicates task registration, not proof that the OS displayed a notification.
- The worker also processes standalone reminders. A 90-second renewable SQLite delivery lease coordinates the web UI, Qt and worker, allowing retry after a crashed UI. Repeated missed standalone events are coalesced into one background notification, then advanced to the next future occurrence. In-app alerts retain existing looping/custom sound; background toasts use Windows notification sound. Notification text can be visible to anyone signed into the same Windows account.
- Latest focused D06: 19 tests passed. Full sequential Python regression: all 46 modules passed, 36 tests skipped (Qt, legacy fixture, PostgreSQL and Android dependencies); the final desktop-only strict-mode guard was added while that suite was running and was separately checked by a 28-test run. Web typecheck/build, 42 core and 88 web tests, and five selected gates passed. Browser test at 390px verified the agenda workflow; a separate test simulated scheduler enable/test/disable responses. These browser mocks do not execute Windows APIs.
- **Not validated:** real Windows Task Scheduler registration, packaged worker invocation, WinRT toast delivery and permissions; PyQt interactive behavior; OS timezone/DST behavior and reboot/wake on Windows; real accessibility technology. Mocked subprocess tests are not a substitute for real Windows acceptance. Existing D04 cloud risks remain.
- No Supabase migration. SQLite creates `calendar_agenda_items`, its index and `reminder_delivery_leases`, and idempotently adds `reminder_enabled`, `reminder_delivered_at`, `reminder_error`. Test a backup before installing an unreleased build. The portable agenda backup does not preserve original created/updated timestamps on restore.

## Windows identity and standalone reminder follow-up

- Both source (`pythonw.exe MainPyQt6.py --d06-agenda-worker`) and packaged executable worker paths are configured. Enabling Windows reminders registers a per-user Start-menu shortcut with AppUserModelID `CraftLife.Desktop.Reminders` and adds the scheduled task; disabling removes both. A test notification button exercises the registration and requests a toast, but a successful API call cannot prove Windows displayed it. Windows may list the sender as CraftLife Reminders, particularly after the first notification. If an older D06 task was previously enabled, disable and re-enable it to register the identity and update its command.
- Mocked identity and task invocations, standalone/agenda retry, completion, concurrency, expired lease and repeat-coalescing are exercised by isolated tests. No real Windows 11, permission policy, AppUserModelID registration, toast delivery, Pythonw or packaged build has been tested in this Linux environment. Confirmation on the target machine is mandatory.

- Delivery is best effort, not exactly-once: a crash after Windows accepts a toast but before SQLite commits the delivered state can produce a duplicate on retry. The Windows Settings sender may appear only after registration and a first test toast; availability and naming depend on Windows indexing and policy. Older D06 task installations should be disabled and re-enabled after updating.
