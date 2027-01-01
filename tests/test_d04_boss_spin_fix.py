"""Boss reward queue to cloud pet-spin ordering with an isolated SQLite DB."""
import json
import unittest
from unittest.mock import MagicMock, patch
from tests.harness import TempDatabase
import sync_service
import cloud_api

class BossSpinTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('boss_spin_d04')
        cls.guild = cls.db.create_guild(cls.uid, 'Spin test guild')['guild_id']
        cls.db.save_cloud_user_link(cls.uid, 'cloud-id', 'owner@example.invalid')
        cls.key, cls.boss = next(iter(cls.db.BOSSES.items()))

    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None, None, None)

    def setUp(self):
        conn = self.db.get_conn()
        conn.execute("DELETE FROM sync_queue WHERE local_user_id=?", (self.uid,)); conn.commit()
        self.svc = sync_service.CloudSyncService(); self.svc.cloud = MagicMock()
        self.svc.ensure_session = MagicMock(return_value=True)
        self.svc.cloud.claim_boss_reward_cloud.return_value = {'ok': True}

    def reward(self):
        conn = self.db.get_conn()
        rid = conn.execute('INSERT INTO boss_rewards(user_id,guild_id,boss_name,boss_tier,xp_reward,gold_reward,member_count) VALUES(?,?,?,?,?,?,?)',
                           (self.uid,self.guild,self.boss['name'],self.boss['tier'],0,120,1)).lastrowid
        conn.commit()
        self.assertTrue(self.db.claim_boss_reward(rid,self.uid)['ok'])
        return rid

    def test_two_wins_same_boss_have_independent_idempotent_claims(self):
        self.reward(); self.reward()
        jobs = self.db.get_unsettled_boss_reward_jobs(self.uid)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(len({json.loads(j['payload'])['idempotency_key'] for j in jobs}), 2)
        with patch.object(sync_service, 'db', self.db):
            self.svc.settle_boss_rewards_before_spin(self.uid)
        self.assertEqual(self.svc.cloud.claim_boss_reward_cloud.call_count, 2)
        self.assertEqual(self.db.get_unsettled_boss_reward_jobs(self.uid), [])

    def test_spin_waits_for_reward_credit_and_no_double_claim(self):
        self.reward()
        ledger = {'gold': 0, 'keys': set(), 'calls': []}
        cloud = MagicMock()
        def claim(boss, members, idem):
            ledger['calls'].append('claim')
            if idem not in ledger['keys']:
                ledger['keys'].add(idem); ledger['gold'] += 120
            return {'ok':True}
        def spin(idem):
            ledger['calls'].append('spin')
            if ledger['gold'] < 120: raise RuntimeError('insufficient_balance')
            ledger['gold'] -= 120
            return {'ok':True, 'pet_id':'test', 'cost':120}
        cloud.claim_boss_reward_cloud.side_effect = claim
        cloud.spin_pet_cloud.side_effect = spin
        cloud.fetch_cloud_pets.return_value = {}
        self.svc.cloud = cloud
        store = MagicMock()
        with patch.object(sync_service, 'db', self.db), patch.object(cloud_api, 'get_cloud_service', return_value=cloud), \
             patch.object(cloud_api, 'get_sync_service', return_value=self.svc), patch.object(cloud_api, 'get_store', return_value=store):
            result = cloud_api.pets_cloud_spin(self.uid, 'spin-key')
            self.svc.settle_boss_rewards_before_spin(self.uid)
        self.assertTrue(result['ok'])
        self.assertEqual(ledger['calls'], ['claim','spin'])
        self.assertEqual(ledger['gold'], 0)

    def test_lost_ack_retry_uses_same_key_without_duplicate_credit(self):
        self.reward()
        credited = set()
        calls = []
        def claim(boss, members, idem):
            calls.append(idem)
            credited.add(idem)
            if len(calls) == 1:
                raise RuntimeError('response lost after server commit')
            return {'ok': True, 'replay': True}
        self.svc.cloud.claim_boss_reward_cloud.side_effect = claim
        with patch.object(sync_service, 'db', self.db):
            with self.assertRaisesRegex(RuntimeError, 'boss_rewards_pending'):
                self.svc.settle_boss_rewards_before_spin(self.uid)
            self.svc.settle_boss_rewards_before_spin(self.uid)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(len(credited), 1)
        self.assertEqual(self.db.get_unsettled_boss_reward_jobs(self.uid), [])

    def test_network_failure_preserves_job_and_blocks_spin(self):
        self.reward()
        before = self.db.get_unsettled_boss_reward_jobs(self.uid)[0]
        self.svc.cloud.claim_boss_reward_cloud.side_effect = RuntimeError('offline')
        with patch.object(sync_service, 'db', self.db), patch.object(cloud_api, 'get_cloud_service', return_value=self.svc.cloud), \
             patch.object(cloud_api, 'get_sync_service', return_value=self.svc):
            with self.assertRaisesRegex(RuntimeError, 'boss_rewards_pending'):
                cloud_api.pets_cloud_spin(self.uid, 'spin-key')
        self.svc.cloud.spin_pet_cloud.assert_not_called()
        after = self.db.get_unsettled_boss_reward_jobs(self.uid)[0]
        self.assertEqual(json.loads(before['payload'])['idempotency_key'], json.loads(after['payload'])['idempotency_key'])
        self.assertEqual(after['status'], 'retry')
