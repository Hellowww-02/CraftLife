"""Deterministic scenario matrix for D09; estimates, not play-test outcomes.

The calculation mirrors documented boss ordering (block, percentage mitigation,
flat mitigation) and reward rounding. The item/talent/pet inputs are explicit
hypothetical aggregate stats, not asserted to be actual obtainable loadouts.
"""
import csv
import sys
from math import floor

LEVELS = (1, 10, 30, 60)
HEROES = ('warrior', 'mage', 'archer', 'healer', 'rogue')
LOADOUTS = {
    'none': dict(dmg=0, reduction=0, xp=1.0, gold=1.0, block=0),
    'mixed_hypothetical': dict(dmg=15, reduction=5, xp=1.12, gold=1.10, block=10),
}
FOES = {'weak': 20, 'standard': 40, 'strong': 80}
ATTACK = {'mage': 20, 'archer': 15, 'rogue': 25}
DEFENSE = {'warrior': 50, 'healer': 15}
COST = {'warrior':10, 'mage':15, 'archer':10, 'healer':20, 'rogue':15}

def scenario(hero, level, loadout, foe, mode):
    x = LOADOUTS[loadout]; boss_attack = FOES[foe]
    hp = int((50+(level-1)*10) * (1.10 if hero == 'warrior' else 1))
    raw_hit = (25+x['dmg']+(3 if hero=='rogue' else 0)) // 2
    # Critical maximum light attack; assumes fixed maximum incoming boss hit.
    hit = floor(raw_hit*(100+ATTACK.get(hero,0))/100)
    raw_incoming = max(0,boss_attack-x['block'])
    incoming = floor(raw_incoming*(100-DEFENSE.get(hero,0))/100)
    incoming = max(0,incoming-x['reduction']-(2 if hero=='healer' else 0))
    xp_mult = round(x['xp'] + (0.08 if hero=='mage' else 0), 4)
    gold_mult = round(x['gold'] + (0.06 if hero=='archer' else 0), 4)
    # Three 100-XP/100-gold rewards, with one skill cast before them.
    xp = sum(int(100*xp_mult*(1.3 if hero=='mage' else 1)) for _ in range(3))
    gold = sum(round(100*gold_mult*(1.5 if hero=='archer' and i==0 else 1)) for i in range(3))
    # The first skill use and subsequent ordinary hits, no re-cast/heal.
    survival = 1 if incoming >= hp else 1 + ((hp-1-incoming)//max(1,raw_incoming-x['reduction']-(2 if hero=='healer' else 0)))
    return [hero,level,loadout,foe,mode,hp,COST[hero],raw_hit,hit,incoming,survival,xp,gold,30 if hero=='healer' else 0]

def main():
    print('# Hypothetical deterministic max-roll comparison; not an empirical balance or achievable-loadout claim.',file=sys.stderr)
    writer=csv.writer(sys.stdout);writer.writerow(['class','level','loadout','boss','mode','max_hp','skill_mp','light_without_skill','light_with_skill','first_counter','estimated_turns_before_defeat','xp_3_rewards','gold_3_rewards','heal_up_to'])
    for hero in HEROES:
        for level in LEVELS:
            for loadout in LOADOUTS:
                for foe in FOES:
                    for mode in ('solo','guild_per_player'):
                        writer.writerow(scenario(hero,level,loadout,foe,mode))
if __name__=='__main__': main()
