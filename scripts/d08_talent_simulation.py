"""Reproducible D08 candidate analysis; does not change game state or rules."""
from itertools import combinations
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database import TALENTS

LEVELS = (5, 10, 15, 30, 60, 100)
TIER_COSTS = {1: 1, 2: 2, 3: 3}
EFFECTS = ('boss_dmg', 'hp_reduc', 'mp_bonus', 'xp_pct', 'gold_pct')


def options(hero, level):
    nodes = [(k, v) for k, v in TALENTS.items() if v['class'] == hero]
    for size in range(len(nodes) + 1):
        for group in combinations(nodes, size):
            tiers = {v['tier'] for _, v in group}
            if any(level < node['tier'] * 5 for _, node in group): continue
            if 2 in tiers and 1 not in tiers or 3 in tiers and 2 not in tiers: continue
            cost = sum(TIER_COSTS[node['tier']] for _, node in group)
            if cost > level // 5: continue
            effects = {kind: sum(node['buff'].get(kind, 0) for _, node in group) for kind in EFFECTS}
            yield cost, effects


def main():
    print('D08 candidate, fresh character only: points=level//5; tier costs 1/2/3; current buff catalog.')
    print('Maxima are independent build maxima, not necessarily simultaneous. No rebirth or legacy migration modeled.')
    print('class level builds max-spent max-boss max-reduction max-mp max-xp% max-gold%')
    for hero in ('warrior', 'mage', 'archer', 'healer', 'rogue'):
        for level in LEVELS:
            builds = list(options(hero, level))
            maxima = [max(effect[key] for _, effect in builds) for key in EFFECTS]
            print(hero, level, len(builds), max(cost for cost, _ in builds), *maxima)

if __name__ == '__main__': main()
