# D07 — Forge presentation

Status: maintainer confirmed successful. Independent browser/theme, reduced-motion, native Qt and packaged Windows verification remains unrecorded; confirmation does not imply those checks were performed. Desktop only. D06 was confirmed successful by the maintainer.

## Audit

- React Forge shows item stars and uses item id as the enchant command target. Existing preview duplicates the backend constants, prints raw buff keys, rounds to one decimal and prefixes a next-level total with `+`, suggesting a delta. It also multiplies the boolean revive buff and omits the backend's integer truncation of MP.
- `database.enchant_item` selects the first owned inventory row for an item id, costs `(level+1)*50` XP, caps at five and does not change item ids. Equipped aggregate effects are calculated by `recalculate_all_buffs`; duplicate rows can make the target differ from the equipped maximum. Do not change transaction/game rules in a presentation phase.
- The API provides `/api/catalog/enchant` with max and base XP but not full preview details. The React catalog comes from backend bootstrap; legacy Qt Shop has its own existing enchant controls and must retain them. Cloud/Android behavior is outside this desktop presentation scope.
- Existing forge stage is 200×170 with looping animation only while forging; reduced-motion CSS exists. Enlarge the stage, preserve item selection, interaction, error/empty/max states and theme tokens, and ensure accessible stars and keyboard focus.

## Implementation plan

1. Add a read-only, authenticated desktop preview derived in Python from the same inventory target and backend constants; show semantic numeric effects (including integer MP and non-scaling revive) and cost without changing persisted or gameplay values. Clearly say preview is item-specific and requires equipment to contribute to active totals. Handle unknown buffs without falsely inventing values.
2. Add localizable semantic labels, units, state, headings and errors. Format display values in the active locale with up to three decimals; identify next values as totals and show max level without inventing a next level.
3. Use the preview and backend response to drive a visually prominent, responsive forge; preserve interactions and avoid overwriting server result with guessed outcomes. Keep Qt existing functionality and expose accurate accessible level where possible.
4. Test 0–5, all catalog keys, XP/cost, no-buff, boolean, integer MP, invalid/unowned, target duplication, and unchanged DB. Run local API, responsive desktop/browser interaction, both languages, error/success, reduced motion, themes, typecheck/build and regressions. Report any Windows/Qt/cloud limits honestly.

## Implemented and verification so far

- Added read-only desktop preview route and localized semantic effect UI; the existing enchant transaction remains unchanged. The desktop Qt list now includes accessible filled/empty stars and level text.
- `python3 -m unittest tests.test_d07_forge tests.test_d05_active_buffs tests.test_api_contract tests.test_d06_agenda_schema tests.test_d06_agenda_scheduler tests.test_d06_standalone_reminders tests.test_m05_container`: 56 passed before final connection-close change; D07 focused suite must be rerun.
- `npm run typecheck`, `npm test`, `npm run build` and five selected verification gates passed before final selection-handler change. Browser interaction, multiple themes, reduced motion and native Qt still require verification.
- No SQLite/Supabase migrations. Android unchanged.

## Maintainer acceptance

The maintainer confirmed D07 successful and authorized starting D08. The exact test environment and coverage for this confirmation were not specified.
