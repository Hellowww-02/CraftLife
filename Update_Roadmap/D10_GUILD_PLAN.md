# D10 — Guild redesign plan

Status: implementation complete; maintainer confirmation pending. D09 confirmed successful by maintainer. Desktop only; do not change Android or deploy cloud. Preserve D03 reward session behavior and D09 skill semantics.

## Inventory before implementation

- Admin warning; no-guild create with name/description, join by ID, invitation accept/reject, previously earned rewards.
- Guild header, level/XP progress, stats, description editing and friend invitations for leader, chat, leave confirmation.
- Leader/member roster, current user/leader indications, leader kick and leadership transfer.
- Boss list and tier filter, selection, one-person/team launch, participant selection, active boss HP, attack light/heavy/block/ultimate, quick-heal, battle log and combat feedback.
- Custom boss creation, friend invitation, chat send/clear, incoming invites and leader join-request approve/reject.
- Class skill and MP, pending boss reward list, auto-open once per account/session, individual claims, errors and asynchronous refresh.

## Generated reference and adaptation

`assets/d10-guild-reference.png` is a generated conceptual reference, not a screenshot or a source of real game facts. It features a compact guild identity band, a clear progress summary, a roster/combat split and a utility area. Adapt the hierarchy into CraftLife's existing 12 theme tokens; retain all existing actions and the established arena rather than copy invented roles, stats, online status, quest systems, currency or keyboard shortcuts. Long strings, small viewports, visible focus, semantic controls, bilingual strings and reduced motion remain requirements. No generated asset is necessary at runtime.

## Implementation and verification sequence

1. Inspect role-specific, no-guild, arena, chat, reward, loading/error and dialog states; inventory is above.
2. Establish theme-aware responsive layout and clear role/task grouping while retaining handlers, server calls and D03/D09 behavior; add accessible labels where changed.
3. Verify typecheck, web unit/build, Python API and existing D03/D09 tests; exercise browser workflows, keyboard, both languages, 12 themes, reduced motion, long names and narrow widths. Record which scenarios are automated or blocked. Do not claim real Windows/PyQt WebEngine verification without that environment.
4. Update i18n, README, changelog, release draft and report concrete files/commands. D10 remains open until all code and available tests are complete; request maintainer confirmation before D11.

## First implementation and evidence

The generated reference was inspected before coding: its identity band, compact metrics and roster/combat split informed the layout; fictional reference data was not implemented. The existing components, handlers, dialogs, reward state and combat logic remain in place. First-pass CSS uses CraftLife theme tokens for new surfaces, offers a two-column desktop roster/arena and a single-column narrow layout, and adds focus styling, long-name wrapping and labels for selected existing controls. The no-guild create/join cards are responsive. This is not yet a completed accessibility or theme audit; numerous legacy dialog/content colors remain hard-coded and need review.

Verification to date: `npm run typecheck` passed; `npm test` passed 42 core and 88 web tests; `npm run build` passed; 37 Python D03/D09/API tests passed. Playwright CLI against a temporary local database: leader guild rendered; chat opened and closed; boss selected; raid team dialog opened/cancelled; one-person battle started; Warrior skill and light attack applied; the 390-pixel viewport reported client width 390 and scroll width 390. Browser console included an existing MusicPlayer audio error; no conclusion about its origin was established. Test screenshots in the workspace are evidence, not shipping assets. Full role/action coverage, 12-theme contrast, both languages, reduced-motion, long-data, no-guild flow, focus and Windows/PyQt WebEngine verification remain outstanding.

## Implementation update and verification boundaries

The second pass adds focus trapping and return to the opener, Escape and dialog labels for Guild dialogs; labels for boss selectors/custom boss fields; a visible boss catalog loading/error/retry state; chat loading/error/empty feedback and preservation of message text after send failure; edit of an initially empty Guild description; contextual member action names and kick confirmation. Numeric stat colors use theme text for improved light-theme readability. Reduced-motion rules suppress Guild decorative motion. The API and game rules were not modified.

Latest checks: web/core typecheck and build passed; web/core unit tests 130 passed; selected Python regression 46 passed; five gates syntax/types/i18n/database/API passed, with 4,909 strings per language. Browser testing used isolated local data: no-guild create; leader, member restrictions, kick cancel/accept, chat focus/Escape/return, catalog failure/retry, chat send failure retaining text, long name at 390px, and 12 palettes with no document overflow. A prior CLI check exercised boss selection, team-dialog cancel, one-person battle and Warrior skill. The 12-palette check was not a complete contrast audit; Indonesian runtime navigation, all theme/dialog combinations, all combat/invitation/reward actions, full regression after D10, real Windows and native WebEngine remain unverified. The browser console had a MusicPlayer audio error outside the Guild test; test Python emitted SQLite resource warnings. Therefore D10 code is implemented, but the full verification requirements have not been met; do not describe the phase as fully verified or ask for final acceptance until the remaining applicable scenarios are run.

## Final implementation pass — verification and limitations

The live language toggle previously changed the badge without loading the selected catalogue. It now loads a complete catalogue before updating the UI, ignores out-of-order results, and retains bundled translations when the API is offline. Three unit tests cover switching, race order and offline fallback. Browser checks verified the D10 boss selector label switches between Indonesian and English; this is not a complete translation audit.

Additional Playwright CLI tests used isolated temporary databases: request submission, leader acceptance and rejection, invitation send/accept/reject, reward claim, initially empty description save, successful chat send, custom boss creation, selecting a raid team, boss start, skill, block, light/heavy and ultimate attacks. SQLite records confirmed the invite/request statuses, reward claim and custom boss. Sequential desktop Python regression: 53 modules, 688 tests, 36 skipped, zero failures. Core/web Vitest: 42/91 passing. Typecheck and production build passed. The existing 12-palette test checks overflow by injected tokens, not visual contrast for every control or dialog. Native Windows, executable packaging, PyQt WebEngine, comprehensive screen-reader and contrast testing are not available in this environment; no claim of passing those checks. A MusicPlayer console error was seen independently of these Guild workflows; its cause remains unconfirmed. No Android or cloud deployment was made. Await maintainer confirmation before D11.
