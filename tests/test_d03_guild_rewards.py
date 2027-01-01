"""Reward claim ownership, atomicity and concurrency using isolated SQLite."""
import threading
import unittest
from unittest.mock import patch
from tests.harness import TempDatabase

class GuildRewardsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('d03owner')
        cls.other = cls.ctx.make_user('d03other')
        cls.guild = cls.db.create_guild(cls.uid, 'D03 Guild')['guild_id']

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def create_reward(self, xp=20, gold=30):
        conn = self.db.get_conn()
        cur = conn.execute('INSERT INTO boss_rewards(user_id,guild_id,boss_name,boss_tier,xp_reward,gold_reward) VALUES(?,?,?,?,?,?)',
                           (self.uid,self.guild,'Test Boss','normal',xp,gold))
        conn.commit()
        return cur.lastrowid

    def test_claim_once_and_owner_checked(self):
        rid = self.create_reward()
        before = self.db.get_user(self.uid)
        self.assertFalse(self.db.claim_boss_reward(rid, self.other)['ok'])
        self.assertTrue(self.db.claim_boss_reward(rid, self.uid)['ok'])
        self.assertFalse(self.db.claim_boss_reward(rid, self.uid)['ok'])
        after = self.db.get_user(self.uid)
        self.assertEqual(after['total_gold_earned'] - before['total_gold_earned'], 30)
        self.assertFalse(any(r['id'] == rid for r in self.db.get_unclaimed_boss_rewards(self.uid)))

    def test_unsuccessful_award_is_not_marked_claimed(self):
        rid = self.create_reward()
        with patch.object(self.db, 'gain_xp_gold', return_value={'ok': False, 'msg':'locked'}):
            result = self.db.claim_boss_reward(rid, self.uid)
        self.assertFalse(result['ok'])
        self.assertTrue(any(r['id'] == rid for r in self.db.get_unclaimed_boss_rewards(self.uid)))

    def test_exception_rolls_back_partial_reward_writes(self):
        rid = self.create_reward()
        before = self.db.get_user(self.uid)
        def broken(uid, xp, gold):
            self.db.update_user(uid, gold=before['gold'] + 999)
            raise RuntimeError('injected failure')
        with patch.object(self.db, 'gain_xp_gold', side_effect=broken):
            result = self.db.claim_boss_reward(rid, self.uid)
        self.assertFalse(result['ok'])
        self.assertEqual(self.db.get_user(self.uid)['gold'], before['gold'])
        self.assertTrue(any(r['id'] == rid for r in self.db.get_unclaimed_boss_rewards(self.uid)))

    def test_nested_rollback_prevents_partial_commit(self):
        rid = self.create_reward()
        before = self.db.get_user(self.uid)
        def broken(uid, xp, gold):
            self.db.get_conn().rollback()
            self.db.update_user(uid, gold=before['gold'] + 999)
            return {'ok': True, 'leveled_up': False}
        with patch.object(self.db, 'gain_xp_gold', side_effect=broken):
            result = self.db.claim_boss_reward(rid, self.uid)
        self.assertFalse(result['ok'])
        self.assertEqual(self.db.get_user(self.uid)['gold'], before['gold'])
        self.assertTrue(any(r['id'] == rid for r in self.db.get_unclaimed_boss_rewards(self.uid)))

    def test_cloud_queue_error_rolls_back_local_award(self):
        boss = next(iter(self.db.BOSSES.values()))
        conn = self.db.get_conn()
        rid = conn.execute('INSERT INTO boss_rewards(user_id,guild_id,boss_name,boss_tier,xp_reward,gold_reward) VALUES(?,?,?,?,?,?)',
                           (self.uid, self.guild, boss['name'], boss['tier'], 1, 1)).lastrowid
        conn.commit()
        before = self.db.get_user(self.uid)
        with patch.object(self.db, '_queue_cloud_econ', side_effect=RuntimeError('queue failure')):
            result = self.db.claim_boss_reward(rid, self.uid)
        self.assertFalse(result['ok'])
        self.assertEqual(self.db.get_user(self.uid)['gold'], before['gold'])
        self.assertTrue(any(r['id'] == rid for r in self.db.get_unclaimed_boss_rewards(self.uid)))

    def test_cloud_queue_is_committed_with_claim(self):
        import json
        uid = self.ctx.make_user('d03cloud')
        gid = self.db.create_guild(uid, 'Cloud Queue Guild')['guild_id']
        self.db.save_cloud_user_link(uid, 'd03-cloud-test-id', 'test@example.invalid')
        key, boss = next(iter(self.db.BOSSES.items()))
        conn = self.db.get_conn()
        rid = conn.execute('INSERT INTO boss_rewards(user_id,guild_id,boss_name,boss_tier,xp_reward,gold_reward,member_count) VALUES(?,?,?,?,?,?,?)',
                           (uid, gid, boss['name'], boss['tier'], 5, 5, 1)).lastrowid
        conn.commit()
        result = self.db.claim_boss_reward(rid, uid)
        self.assertTrue(result['ok'], result)
        row = conn.execute("SELECT payload FROM sync_queue WHERE local_user_id=? AND entity_type='boss_reward'", (uid,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(row['payload'])['boss_key'], key)
        self.assertFalse(self.db.claim_boss_reward(rid, uid)['ok'])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_queue WHERE local_user_id=? AND entity_type='boss_reward'", (uid,)).fetchone()[0], 1)

    def test_level_up_and_active_buffs_still_apply(self):
        uid = self.ctx.make_user('d03buff')
        gid = self.db.create_guild(uid, 'Buff Guild')['guild_id']
        self.db.update_user(uid, level=1, xp=145, total_xp_earned=0, xp_multiplier=1.0, gold_multiplier=1.0)
        self.db.set_skill_buffs(uid, {'xp_multiplier': 2.0, 'xp_remaining': 1})
        conn = self.db.get_conn()
        rid = conn.execute('INSERT INTO boss_rewards(user_id,guild_id,boss_name,boss_tier,xp_reward,gold_reward) VALUES(?,?,?,?,?,?)',
                           (uid,gid,'Buff Boss','normal',10,7)).lastrowid
        conn.commit()
        result = self.db.claim_boss_reward(rid, uid)
        self.assertTrue(result['ok'], result)
        self.assertTrue(result['leveled_up'])
        after = self.db.get_user(uid)
        self.assertEqual(after['level'], 2)
        self.assertEqual(after['xp'], 15)
        self.assertEqual(after['total_xp_earned'], 20)
        self.assertFalse(self.db.get_skill_buffs(uid).get('xp_remaining'))

    def test_concurrent_claim_only_awards_once(self):
        rid = self.create_reward(xp=0, gold=40)
        before = self.db.get_user(self.uid)
        barrier = threading.Barrier(2)
        results = []
        def worker():
            barrier.wait()
            try: results.append(self.db.claim_boss_reward(rid, self.uid))
            finally: self.db.reset_connection()
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(15)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sum(bool(r['ok']) for r in results), 1)
        after = self.db.get_user(self.uid)
        self.assertEqual(after['total_gold_earned'] - before['total_gold_earned'], 40)

if __name__ == '__main__': unittest.main()
