"""Local boss gold is spendable by desktop spins, even for linked accounts."""
import json
import threading
import unittest
import urllib.request
from unittest.mock import patch
from tests.harness import LiveApiServer

class LocalSpinTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LiveApiServer('local-spin-test'); cls.server.__enter__()
        cls.db = cls.server.db; cls.uid = cls.server.uid
        cls.db.save_cloud_user_link(cls.uid, 'fake-cloud-id', 'test@example.invalid')
        cls.guild = cls.db.create_guild(cls.uid, 'Spin local test')['guild_id']

    @classmethod
    def tearDownClass(cls): cls.server.__exit__(None, None, None)

    def post(self, path):
        req = urllib.request.Request(self.server.base + path, data=b'{}',
                                     headers={'Content-Type':'application/json'}, method='POST')
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read())

    def test_linked_account_spins_using_local_boss_gold_not_server_wallet(self):
        self.db.update_user(self.uid, gold=0, gold_multiplier=1.0)
        conn = self.db.get_conn()
        boss = next(iter(self.db.BOSSES.values()))
        rid = conn.execute('INSERT INTO boss_rewards(user_id,guild_id,boss_name,boss_tier,xp_reward,gold_reward,member_count) VALUES(?,?,?,?,?,?,?)',
                           (self.uid,self.guild,boss['name'],boss['tier'],0,self.db.SPIN_COST,1)).lastrowid
        conn.commit()
        claimed = self.post(f'/api/guild/rewards/{rid}/claim')
        self.assertTrue(claimed['result']['ok'], claimed)
        self.assertEqual(claimed['user']['gold'], self.db.SPIN_COST)
        import cloud_api
        with patch.object(cloud_api, 'pets_cloud_spin', side_effect=AssertionError('desktop must not call cloud spin')), \
             patch.object(self.db, 'check_achievements'):
            response = self.post('/api/pets/spin')
        self.assertTrue(response['result']['ok'], response)
        self.assertEqual(response['user']['gold'], 0)
        self.assertEqual(len(response['userPets']), 1)
        self.assertEqual(self.db.get_spin_state(self.uid)['spins_total'], 1)

    def test_two_concurrent_spins_cannot_spend_same_balance(self):
        self.db.update_user(self.uid, gold=self.db.SPIN_COST)
        barrier = threading.Barrier(2); results = []
        def worker():
            try:
                barrier.wait(); results.append(self.db.spin_pet(self.uid))
            finally: self.db.reset_connection()
        threads = [threading.Thread(target=worker) for _ in range(2)]
        with patch.object(self.db, 'check_achievements'):
            for t in threads: t.start()
            for t in threads: t.join(20)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sum(bool(r['ok']) for r in results), 1)
        self.assertEqual(self.db.get_user(self.uid)['gold'], 0)
