# D09 — Desktop class skills, local implementation

Status: implementation and isolated regression completed; maintainer acceptance pending. Android and cross-platform skill sync are deliberately deferred. This does not make the wider 2.0.1 release complete. The existing boss entry point still requires a guild even for a one-person encounter; no standalone no-guild boss mode was added.

## Rules

| Class | MP | Boss effect | Other active effect | Passive |
|---|---:|---|---|---|
| Warrior | 10 | Next counterattack −50% | — | Maximum HP +10% |
| Mage | 15 | Next damaging attack +20% | XP ×1.3 for 3 rewards | XP +8% |
| Archer | 10 | Next damaging attack +15% | Gold ×1.5 for 1 reward | Gold +6% |
| Healer | 20 | Next counterattack −15% | Restore up to 30 HP immediately | Incoming HP damage −2 flat |
| Rogue | 15 | Next damaging attack +25% | Next completed daily streak +1 extra | Boss damage +3 flat |

A boss effect belongs to the caster, is valid for up to 24 hours, and is consumed by its qualifying turn only; block and failed attacks do not consume an attack effect, and a kill without a counterattack does not consume a defensive effect. Cast again replaces rather than stacks the existing boss effect, spends MP again, and restarts the 24-hour timer. No class-skill cooldown exists. Boss damage uses integer truncation. Defense applies after block and before flat reduction. Boss skills are self-targeted, not guild-wide; boss attack or killing the boss counters their value. The existing non-boss effects have separate action counters and retain existing override semantics: pet and class XP/gold effects of the same type replace each other; unrelated effects are preserved. A confirmed class switch removes class-owned pending effects, preserving unrelated/pet-owned effects.

Cast, reward balances plus consumption, pet cost/cooldown/effect, daily completion plus reward, and boss turns use serialized SQLite write transactions. The legacy `apply_skill_effect` uses a locked read-modify-write. The `set_skill_buffs` low-level whole-state replacement remains available for compatibility and should not be used for concurrent read-modify-write operations. Level-up checks, boss rewards and D03 claim are covered by the existing regression tests. Ordinary reward notifications/achievements/guild XP are post-commit best-effort; they are not a durable outbox and can be missed after a process failure. A boss kill, its immediate local awards, notifications and created claim records now commit in the same transaction; an injected award failure rolls them back together. D03 reward claim remains atomic. Existing immediate-award plus later-claim behavior is otherwise unchanged.

A caller may supply a `requestId` of 1–128 characters to `/api/skill/use` or `/api/guild/skill`; a successful replay by the same user with the same ID does not spend MP again. Web creates an ID per invocation and suppresses concurrent repeated clicks on each view. If a request fails ambiguously and the caller uses a new ID, the server cannot identify it as the same attempt. Receipts are durable and have no retention policy yet. Qt uses the existing synchronous action and was not exercised here.

## Simulation

Run `python3 scripts/d09_skill_simulation.py`. It produces 240 deterministic combinations: five classes, levels 1/10/30/60, two explicitly hypothetical loadouts, three boss attack values and two per-player context labels. It models maximum light-attack and maximum boss rolls, first-hit mitigation, three reward calls and no recasts. The guild label does not simulate group coordination or server authority, and the hypothetical combined equipment/talent/pet loadout is not proof of an obtainable build. Rounded example (level 1, no loadout, standard incoming 40): Warrior attack 12/incoming 20; Mage 14/40; Archer 13/40; Healer 12/32; Rogue 17/40. The simulation is not a statistical balance certification or playtest.

## Verification and boundaries

- Final sequential Python regression: 53 modules, 688 tests run, 36 skipped, zero failures; includes 30 D09 tests, D03 atomic claims and injected boss-award rollback. Individual module results: `/home/user/craftlife-work/d09-final-regression-index.log`.
- Web typecheck, 42 core and 88 web unit tests, and production build passed. Five selected gates (syntax, types, i18n, database, API) passed. The full all-gates run from the previous update timed out in regression; no full-gate pass is claimed.
- PostgreSQL/pgTAP, real cloud, Android, native Qt, real Windows and packaged executable are not verified. Cross-platform synchronization was not implemented or deployed.
- Full SQLite backup is recommended before upgrade. `d09_skill_receipts` is added automatically and non-destructively; no Supabase migration.
