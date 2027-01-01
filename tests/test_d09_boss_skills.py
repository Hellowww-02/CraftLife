"""Deterministic local combat tests for each class skill."""
import json
import time
import unittest
from unittest.mock import patch
from tests.harness import TempDatabase

class BossSkillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx=TempDatabase();cls.ctx.__enter__();cls.db=cls.ctx.db;cls.db.init_db()
        cls.uid=cls.ctx.make_user('d09boss');cls.gid=cls.db.create_guild(cls.uid,'D09 heroes')['guild_id']
    @classmethod
    def tearDownClass(cls):cls.ctx.__exit__(None,None,None)
    def setUp(self):
        c=self.db.get_conn();c.execute('DELETE FROM boss_battles WHERE guild_id=?',(self.gid,));c.commit()
        self.db.update_user(self.uid,hp=100,max_hp=100,mp=100,max_mp=100,skill_buff_data='{}',last_class_change=None,crit_chance=100,hp_damage_reduction=0,boss_damage_bonus=0)
        c.execute("INSERT INTO boss_battles(guild_id,boss_id,boss_name,boss_hp,boss_max_hp,boss_attack,status,participants,attack_counts,boss_crit_chance) VALUES(?,?,?,?,?,?,?,?,?,?)",(self.gid,'zombie','Zombie',1000,1000,40,'active',json.dumps([self.uid]),'{}',100));c.commit()
    def attack(self,action='light'):
        with patch('random.randint',return_value=1):return self.db.attack_boss(self.uid,self.gid,action)
    def test_class_effects_apply_once(self):
        for hero,hit,incoming in [('warrior',12,20),('mage',14,40),('archer',13,40),('healer',12,34),('rogue',15,40)]:
            with self.subTest(hero=hero):
                self.setUp();self.db.update_user(self.uid,avatar_class=hero)
                self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
                result=self.attack();self.assertTrue(result['ok'],result)
                self.assertEqual(result['user_damage'],hit)
                self.assertEqual(result['actual_damage'],incoming)
                self.assertNotIn('d09_boss',self.db.get_skill_buffs(self.uid))
                self.db.update_user(self.uid,hp=100)
                next_result=self.attack();self.assertEqual(next_result['user_damage'],12);self.assertEqual(next_result['actual_damage'],40)
    def test_expired_and_wrong_class_are_not_applied(self):
        for effect in ({'class':'mage','kind':'attack','percent':20,'expires':int(time.time())-1},
                       {'class':'rogue','kind':'attack','percent':25,'expires':int(time.time())+100}):
            self.setUp();self.db.update_user(self.uid,avatar_class='mage',skill_buff_data=json.dumps({'d09_boss':effect}))
            result=self.attack();self.assertTrue(result['ok'],result);self.assertEqual(result['user_damage'],12)
            self.assertNotIn('d09_boss',self.db.get_skill_buffs(self.uid))
    def test_failed_attack_does_not_consume(self):
        self.db.update_user(self.uid,avatar_class='mage',mp=15)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        self.assertFalse(self.attack('heavy')['ok'])
        self.assertIn('d09_boss',self.db.get_skill_buffs(self.uid))
    def test_switch_clears_owned_boss_effect_but_keeps_unrelated_keys(self):
        self.db.update_user(self.uid,avatar_class='mage',skill_buff_data=json.dumps({'pet_other':99}),last_class_change=None)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        self.assertTrue(self.db.change_class(self.uid,'healer',confirmed=True)['ok'])
        buffs=self.db.get_skill_buffs(self.uid)
        self.assertNotIn('d09_boss',buffs);self.assertNotIn('xp_multiplier',buffs);self.assertEqual(buffs['pet_other'],99)
    def test_defense_retained_on_kill_then_reward_claim(self):
        self.db.update_user(self.uid,avatar_class='warrior',mp=100)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        c=self.db.get_conn(); c.execute('UPDATE boss_battles SET boss_hp=1 WHERE guild_id=?',(self.gid,)); c.commit()
        with patch('random.randint',return_value=1), patch.object(self.db,'check_achievements'):
            result=self.db.attack_boss(self.uid,self.gid,'light')
        self.assertTrue(result['ok'],result); self.assertTrue(result['defeated'])
        self.assertIn('d09_boss',self.db.get_skill_buffs(self.uid))
        reward=c.execute('SELECT id FROM boss_rewards WHERE user_id=? AND guild_id=? ORDER BY id DESC',(self.uid,self.gid)).fetchone()
        self.assertIsNotNone(reward)
        self.assertTrue(self.db.claim_boss_reward(reward[0],self.uid)['ok'])
        self.assertFalse(self.db.claim_boss_reward(reward[0],self.uid)['ok'])
        self.assertIn('d09_boss',self.db.get_skill_buffs(self.uid))
    def test_kill_reward_failure_rolls_back_boss_and_skill(self):
        self.db.update_user(self.uid,avatar_class='mage',mp=100);self.db.use_class_skill(self.uid)
        c=self.db.get_conn();c.execute('UPDATE boss_battles SET boss_hp=1 WHERE guild_id=?',(self.gid,));c.commit()
        before=self.db.get_user(self.uid)
        with patch('random.randint',return_value=1), patch.object(self.db,'gain_xp_gold',side_effect=RuntimeError('reward failure')):
            result=self.db.attack_boss(self.uid,self.gid,'light')
        self.assertFalse(result['ok'])
        boss=c.execute("SELECT status,boss_hp FROM boss_battles WHERE guild_id=?",(self.gid,)).fetchone()
        self.assertEqual((boss['status'],boss['boss_hp']),('active',1))
        self.assertEqual(before['skill_buff_data'],self.db.get_user(self.uid)['skill_buff_data'])

    def test_block_does_not_consume_offensive_skill(self):
        self.db.update_user(self.uid,avatar_class='mage',mp=100)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        result=self.attack('block');self.assertTrue(result['ok'],result)
        self.assertIn('d09_boss',self.db.get_skill_buffs(self.uid))
        self.assertEqual(self.attack()['user_damage'],14)
    def test_boss_write_failure_rolls_back_turn_and_effect(self):
        self.db.update_user(self.uid,avatar_class='mage',mp=100)
        self.db.use_class_skill(self.uid); before=self.db.get_user(self.uid)
        c=self.db.get_conn();c.execute("CREATE TRIGGER d09_boss_fail BEFORE UPDATE OF boss_hp ON boss_battles BEGIN SELECT RAISE(ABORT,'injected'); END");c.commit()
        try:
            result=self.attack();self.assertFalse(result['ok'])
            after=self.db.get_user(self.uid)
            self.assertEqual(before['skill_buff_data'],after['skill_buff_data']);self.assertEqual(before['hp'],after['hp'])
        finally:c.execute('DROP TRIGGER d09_boss_fail');c.commit()

    def test_two_guild_members_keep_skill_state_independent(self):
        other=self.ctx.make_user('d09-second-member')
        c=self.db.get_conn()
        c.execute('INSERT INTO guild_members(guild_id,user_id) VALUES(?,?)',(self.gid,other))
        self.db.update_user(other,guild_id=self.gid,avatar_class='rogue',hp=100,max_hp=100,mp=100,crit_chance=100,boss_damage_bonus=0,skill_buff_data='{}')
        c.execute('UPDATE boss_battles SET participants=? WHERE guild_id=?',(json.dumps([self.uid,other]),self.gid));c.commit()
        self.db.update_user(self.uid,avatar_class='mage');self.db.use_class_skill(self.uid);self.db.use_class_skill(other)
        self.assertTrue(self.attack()['ok'])
        self.assertNotIn('d09_boss',self.db.get_skill_buffs(self.uid))
        self.assertIn('d09_boss',self.db.get_skill_buffs(other))
        with patch('random.randint',return_value=1):
            result=self.db.attack_boss(other,self.gid,'light')
        self.assertEqual(result['user_damage'],15)
        self.assertNotIn('d09_boss',self.db.get_skill_buffs(other))
        c.execute('DELETE FROM guild_members WHERE user_id=?',(other,));c.commit()

    def test_passives_are_applied(self):
        self.db.update_user(self.uid,avatar_class='healer');self.db.update_class_passive_buffs(self.uid)
        self.assertGreaterEqual(self.db.get_user(self.uid)['hp_damage_reduction'],2)
        self.db.update_user(self.uid,avatar_class='rogue');self.db.update_class_passive_buffs(self.uid)
        self.assertGreaterEqual(self.db.get_user(self.uid)['boss_damage_bonus'],3)

if __name__=='__main__':unittest.main()
