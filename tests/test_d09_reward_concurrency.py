"""D09 shared state, retry and rollback tests on isolated local SQLite."""
import json
import threading
import unittest
from unittest.mock import patch
from tests.harness import TempDatabase

class RewardConcurrencyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx=TempDatabase(); cls.ctx.__enter__(); cls.db=cls.ctx.db; cls.db.init_db()
        cls.uid=cls.ctx.make_user('d09-races')
    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None,None,None)
    def setUp(self):
        self.db.update_user(self.uid,avatar_class='mage',mp=100,max_mp=100,xp=0,level=1,gold=0,total_xp_earned=0,total_gold_earned=0,xp_multiplier=1.0,gold_multiplier=1.0,is_locked=0,skill_buff_data='{}')
    def run_parallel(self, jobs):
        barrier=threading.Barrier(len(jobs)); results=[]; errors=[]
        def run(fn):
            try: barrier.wait(); results.append(fn())
            except Exception as e: errors.append(e)
            finally: self.db.reset_connection()
        threads=[threading.Thread(target=run,args=(fn,)) for fn in jobs]
        for t in threads:t.start()
        for t in threads:t.join(20)
        self.assertTrue(all(not t.is_alive() for t in threads)); self.assertFalse(errors,errors)
        return results
    def test_cast_reward_concurrency_preserves_new_boss_effect_and_reward(self):
        for i in range(15):
            self.setUp()
            with patch.object(self.db,'check_achievements'), patch.object(self.db,'log_activity'):
                result=self.run_parallel([lambda:self.db.use_class_skill(self.uid),lambda:self.db.gain_xp_gold(self.uid,10,10)])
            self.assertTrue(all(r['ok'] for r in result)); state=self.db.get_skill_buffs(self.uid)
            self.assertEqual(state['d09_boss']['class'],'mage')
            self.assertIn(state['xp_remaining'], (2,3))
            self.assertEqual(self.db.get_user(self.uid)['total_xp_earned'], result[0].get('xp_gained',result[1].get('xp_gained')))
    def test_parallel_rewards_consume_only_three_boosts_without_lost_balances(self):
        self.db.use_class_skill(self.uid)
        with patch.object(self.db,'check_achievements'), patch.object(self.db,'log_activity'):
            rs=self.run_parallel([lambda:self.db.gain_xp_gold(self.uid,100,1) for _ in range(6)])
        self.assertEqual(sorted(r['xp_gained'] for r in rs),[100,100,100,130,130,130])
        self.assertEqual(self.db.get_user(self.uid)['total_xp_earned'],690)
        self.assertIn('d09_boss',self.db.get_skill_buffs(self.uid))
    def test_failed_reward_rolls_back_consumption_and_currency(self):
        self.db.use_class_skill(self.uid); before=self.db.get_user(self.uid)
        c=self.db.get_conn();c.execute("CREATE TRIGGER d09_reward_failure BEFORE UPDATE OF total_xp_earned ON users BEGIN SELECT RAISE(ABORT,'injected'); END");c.commit()
        try:
            with self.assertRaises(Exception):self.db.gain_xp_gold(self.uid,10,10)
            after=self.db.get_user(self.uid)
            for k in ('xp','gold','skill_buff_data'):self.assertEqual(before[k],after[k])
        finally:c.execute('DROP TRIGGER d09_reward_failure');c.commit()
    def test_pet_cast_is_atomic_and_only_one_cooldown_succeeds(self):
        c=self.db.get_conn();c.execute("DELETE FROM user_pets WHERE user_id=?",(self.uid,))
        c.execute("INSERT INTO user_pets(user_id,pet_id,is_active,level,skill_used_at) VALUES(?, 'dragon',1,10,0)",(self.uid,));c.commit()
        rs=self.run_parallel([lambda:self.db.activate_pet_skill(self.uid,'dragon') for _ in range(2)])
        self.assertEqual(sum(bool(r['ok']) for r in rs),1)
        self.assertEqual(sum(r.get('code')=='cooldown' for r in rs),1)
    def test_pet_and_class_race_preserves_boss_and_last_writer_source(self):
        c=self.db.get_conn();c.execute("DELETE FROM user_pets WHERE user_id=?",(self.uid,))
        c.execute("INSERT INTO user_pets(user_id,pet_id,is_active,level,skill_used_at) VALUES(?,'dragon',1,10,0)",(self.uid,));c.commit()
        for i in range(10):
            self.setUp(); c.execute("UPDATE user_pets SET skill_used_at=0 WHERE user_id=?",(self.uid,));c.commit()
            rs=self.run_parallel([lambda:self.db.use_class_skill(self.uid),lambda:self.db.activate_pet_skill(self.uid,'dragon')])
            self.assertTrue(all(r['ok'] for r in rs),rs)
            buffs=self.db.get_skill_buffs(self.uid)
            self.assertEqual(buffs['d09_boss']['class'],'mage')
            if buffs.get('d09_nonboss_origin') == 'mage':
                self.assertEqual(buffs['xp_multiplier'],1.3)
            else:
                self.assertEqual(buffs['xp_multiplier'],1.3 if self.db.PETS_DATA['dragon']['skill']['base']+self.db.PETS_DATA['dragon']['skill']['per_level']*10 == 30 else 1.0+(self.db.PETS_DATA['dragon']['skill']['base']+self.db.PETS_DATA['dragon']['skill']['per_level']*10)/100)
    def test_pet_override_survives_class_switch(self):
        c=self.db.get_conn();c.execute("DELETE FROM user_pets WHERE user_id=?",(self.uid,))
        c.execute("INSERT INTO user_pets(user_id,pet_id,is_active,level,skill_used_at) VALUES(?,'dragon',1,10,0)",(self.uid,));c.commit()
        self.db.update_user(self.uid,last_class_change=None)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        self.assertTrue(self.db.activate_pet_skill(self.uid,'dragon')['ok'])
        self.assertTrue(self.db.change_class(self.uid,'healer',confirmed=True)['ok'])
        buffs=self.db.get_skill_buffs(self.uid)
        self.assertEqual(buffs['xp_multiplier'],1.3)
        self.assertNotIn('d09_boss',buffs)

    def test_daily_reward_failure_rolls_back_daily_and_skill(self):
        self.db.update_user(self.uid,avatar_class='rogue');self.db.use_class_skill(self.uid)
        self.db.add_daily(self.uid,'Rollback daily')
        c=self.db.get_conn(); did=c.execute('SELECT max(id) FROM dailies WHERE user_id=?',(self.uid,)).fetchone()[0]
        before=self.db.get_user(self.uid)
        with patch.object(self.db,'check_achievements'), patch.object(self.db,'gain_xp_gold',side_effect=RuntimeError('reward failed')):
            with self.assertRaises(RuntimeError): self.db.complete_daily(self.uid,did)
        self.assertEqual(c.execute('SELECT done_today FROM dailies WHERE id=?',(did,)).fetchone()[0],0)
        self.assertEqual(before['skill_buff_data'],self.db.get_user(self.uid)['skill_buff_data'])
        self.assertEqual(before['mp'],self.db.get_user(self.uid)['mp'])

    def test_daily_streak_consumed_only_on_success(self):
        self.db.update_user(self.uid,avatar_class='rogue'); self.db.use_class_skill(self.uid)
        self.db.add_daily(self.uid,'Concurrency daily')
        c=self.db.get_conn(); did=c.execute('SELECT max(id) FROM dailies WHERE user_id=?',(self.uid,)).fetchone()[0]
        with patch.object(self.db,'check_achievements'),patch.object(self.db,'log_task_history'),patch.object(self.db,'log_activity'):
            rs=self.run_parallel([lambda:self.db.complete_daily(self.uid,did) for _ in range(2)])
        self.assertEqual(sum(bool(r['ok']) for r in rs),1)
        self.assertEqual(c.execute('SELECT streak FROM dailies WHERE id=?',(did,)).fetchone()[0],2)
        self.assertIn('d09_boss',self.db.get_skill_buffs(self.uid))
        self.assertNotIn('double_streak',self.db.get_skill_buffs(self.uid))

if __name__=='__main__':unittest.main()
