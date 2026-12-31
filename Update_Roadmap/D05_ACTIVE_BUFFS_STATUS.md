# D05 — Active buffs and display precision

Status: complete; the maintainer confirmed D05 successful. The maintainer confirmed D04 and preceding bug fixes. Desktop only; Android remains untouched.

## Audit

- `recalculate_all_buffs` computes equipped-item, active-pet, guild, rebirth, class and talent contributions. It already stores aggregate multipliers rounded to four decimals; D05 must not change this calculation or persisted values merely for display.
- `get_all_active_buffs` and `get_active_buffs_structured` currently duplicate logic, truncate several numeric effects, and select only the first active pet; the pet description uses unscaled catalog text instead of the effect actually applied at its level. The navbar uses structured values, while Shop and Qt use the separate text list. Guild source lines coexist with totals without explanation.
- `Navbar.tsx` displays buff chips only on wide layouts; `ShopView.tsx` renders the old text representation. The complete source inventory and small-screen accessibility need further design and verification.

## Planned sequence

1. Add tests for zero, fractional and negative-zero formatting in both languages; multiple active pets and level scaling; totals vs contributing sources; equipped-only items, talents, temporary effects and legacy data.
2. Generate a single, structured source-aware display from the actual game rules without changing gameplay. Preserve compatibility of existing API keys and legacy Qt consumers; distinguish aggregate totals from contributions and avoid asserting inactive or unsupported effects.
3. Use localized display formatting of at most three decimals in desktop views, retain full underlying precision, and provide readable, keyboard-accessible details on narrow layouts.
4. Verify local API, browser and Qt where available, selected regressions, typecheck/build, translations, no Android modifications, and document all remaining gaps honestly.

## First implementation increment

- Added display-only `format_buff_number` (up to three decimals, localized decimal separator, no negative zero) and applied it to aggregate structured buffs, guild values and class HP. Gameplay calculations and stored stats were not changed.
- All active pets are listed with names localized from the catalog and the level-scaled passive values actually used in `recalculate_all_buffs`. Both React and legacy Qt text now derive from the same structured list; the Qt title/empty text is localized. A keyboard-operable narrow-screen `details` list replaces the hover-only count.
- Four isolated tests cover formatting, multiple pets, scaling, localization, and preservation of stored values. A 31-test focused Python run passed; five selected gates passed (4,789 i18n keys per language); web typecheck/build and 42 core + 88 web tests passed. Logs are under `/home/user/craftlife-work/d05-*.log`. SQLite ResourceWarnings appeared. No migration or endpoint was added; Android was not modified.

## Completed D05 implementation

- The shared structured result now identifies aggregate totals and source/conditional details separately. Equipped equipment, unlocked talents, guild, class passives, rebirth, temporary skills and all active pets are shown, using the currently implemented gameplay effects rather than multiplying details into totals a second time. Equipment duplicates follow gameplay's strongest-enchant selection; unequipped equipment is excluded.
- Shop and Qt use the shared representation. The React bar labels each line Total or Detail; the compact disclosure explains that details must not be added again. The wide region is scrollable and keyboard-focusable; the compact list is keyboard-operable.
- The locale-aware formatter limits displayed precision to three decimal places. Existing stored values and gameplay calculations remain unchanged. Translation exports include the new labels; the default API translation allowlist does not include the new D05 keys. The React UI loads the exported bundle, as exercised in the browser test.

## Verification and limitations

- Six isolated D05 tests passed, including actual pet level scaling, English and Indonesian formatting, equipment, guild, talent, class, temporary skills and unchanged persisted gameplay values. A focused 45-test regression passed.
- All 43 Python test modules passed when run sequentially; 36 tests were skipped (Qt unavailable, missing legacy fixture, PostgreSQL and Android-related dependencies). Five gates passed: syntax, i18n, API, sync, and no-secrets. Web typecheck/build, 42 core tests and 88 web tests passed.
- Playwright/Chromium against a disposable local database verified the 390px keyboard disclosure, pet/equipment data, explanation, wide desktop labels and focus, and Shop detail notice. Log: `/home/user/craftlife-work/d05-browser-test.log`.
- PyQt6 is not installed in this environment, so interactive Qt verification remains a manual acceptance item. No Windows desktop or assistive-technology test was performed. No Android files were changed. Prior D04 cloud limitations remain; D05 does not resolve them.

## Manual acceptance

Open the desktop app with equipped gear, multiple active pets and unlocked/temporary effects. Confirm the totals, separately labelled details, language switching and narrow-window layout in the user's actual installation. D05 has no migration and does not alter gameplay rounding or values.
