# D08 desktop-local talent balance

The desktop retains all 30 stable talent keys and previously unlocked nodes. Legacy points spent remain charged at the historical cost; new unlocks cost 1, 2 and 3 points by tier. One point is earned for each new five-level high-water milestone. Following a class change, all points and nodes are forfeited and only previously unreached milestones yield points. A drop in level or rebirth does not award the same milestone twice. The historical high water before this migration cannot be reconstructed when the user is already below their previous peak.

| Class | Key | Tier | Cost | Effect |
|---|---|---:|---:|---|
| warrior | warrior_t1_skin | 1 | 1 | hp_reduc: 4 |
| warrior | warrior_t1_rage | 1 | 1 | boss_dmg: 4 |
| warrior | warrior_t2_chest | 2 | 2 | gold_pct: 8 |
| warrior | warrior_t2_veteran | 2 | 2 | xp_pct: 8 |
| warrior | warrior_t3_jugg | 3 | 3 | hp_reduc: 10 |
| warrior | warrior_t3_slayer | 3 | 3 | boss_dmg: 10 |
| mage | mage_t1_mana | 1 | 1 | mp_bonus: 10 |
| mage | mage_t1_mind | 1 | 1 | xp_pct: 6 |
| mage | mage_t2_alch | 2 | 2 | gold_pct: 8 |
| mage | mage_t2_flow | 2 | 2 | mp_bonus: 15 |
| mage | mage_t3_arch | 3 | 3 | xp_pct: 15 |
| mage | mage_t3_hex | 3 | 3 | boss_dmg: 10 |
| archer | archer_t1_keen | 1 | 1 | xp_pct: 6 |
| archer | archer_t1_scout | 1 | 1 | gold_pct: 6 |
| archer | archer_t2_tracker | 2 | 2 | boss_dmg: 5 |
| archer | archer_t2_quiver | 2 | 2 | gold_pct: 8 |
| archer | archer_t3_deadeye | 3 | 3 | boss_dmg: 12 |
| archer | archer_t3_ranger | 3 | 3 | xp_pct: 15 |
| healer | healer_t1_medic | 1 | 1 | hp_reduc: 4 |
| healer | healer_t1_bless | 1 | 1 | xp_pct: 8 |
| healer | healer_t2_charity | 2 | 2 | gold_pct: 8 |
| healer | healer_t2_prayer | 2 | 2 | mp_bonus: 15 |
| healer | healer_t3_guard | 3 | 3 | hp_reduc: 10 |
| healer | healer_t3_holy | 3 | 3 | boss_dmg: 8 |
| rogue | rogue_t1_pick | 1 | 1 | gold_pct: 6 |
| rogue | rogue_t1_nimble | 1 | 1 | xp_pct: 6 |
| rogue | rogue_t2_shadow | 2 | 2 | hp_reduc: 4 |
| rogue | rogue_t2_loot | 2 | 2 | gold_pct: 10 |
| rogue | rogue_t3_phantom | 3 | 3 | gold_pct: 15 |
| rogue | rogue_t3_assassin | 3 | 3 | boss_dmg: 12 |

## Exhaustive fresh-user simulation

At each level all 64 subsets per class are enumerated; invalid prerequisites and overspending are filtered. Effect maxima are independent, not one combined build. Results exclude equipment, pets, skills and guild bonuses and are not a combat or real-player outcome model.

```text
D08 candidate, fresh character only: points=level//5; tier costs 1/2/3; current buff catalog.
Maxima are independent build maxima, not necessarily simultaneous. No rebirth or legacy migration modeled.
class level builds max-spent max-boss max-reduction max-mp max-xp% max-gold%
warrior 5 3 1 4 4 0 0 0
warrior 10 4 2 4 4 0 0 0
warrior 15 8 3 4 4 0 8 8
warrior 30 21 6 14 14 0 8 8
warrior 60 40 12 14 14 0 8 8
warrior 100 40 12 14 14 0 8 8
mage 5 3 1 0 0 10 6 0
mage 10 4 2 0 0 10 6 0
mage 15 8 3 0 0 25 6 8
mage 30 21 6 10 0 25 21 8
mage 60 40 12 10 0 25 21 8
mage 100 40 12 10 0 25 21 8
archer 5 3 1 0 0 0 6 6
archer 10 4 2 0 0 0 6 6
archer 15 8 3 5 0 0 6 14
archer 30 21 6 17 0 0 21 14
archer 60 40 12 17 0 0 21 14
archer 100 40 12 17 0 0 21 14
healer 5 3 1 0 4 0 8 0
healer 10 4 2 0 4 0 8 0
healer 15 8 3 0 4 15 8 8
healer 30 21 6 8 14 15 8 8
healer 60 40 12 8 14 15 8 8
healer 100 40 12 8 14 15 8 8
rogue 5 3 1 0 0 0 6 6
rogue 10 4 2 0 0 0 6 6
rogue 15 8 3 0 4 0 6 16
rogue 30 21 6 12 4 0 6 31
rogue 60 40 12 12 4 0 6 31
rogue 100 40 12 12 4 0 6 31
```

Tier 2 is first affordable at level 15 following a tier 1 purchase; a tier 3 node first becomes affordable at level 30. All six nodes cost 12 points, reached at level 60. Rebalanced nodes: Hexer 6 → 10 boss damage, Holy Strike 6 → 8, Assassin 8 → 12. Other existing effects are retained. Existing users of those nodes have derived buffs recalculated at startup. Legacy, rebirth, multiplayer, boss survivability and economy outcomes require additional tests beyond this static simulation.
