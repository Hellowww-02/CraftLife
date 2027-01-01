"""D08: an unlock validates and spends atomically under concurrency."""
import threading
import unittest
from unittest.mock import patch
from tests.harness import TempDatabase


class TalentAtomicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db(); cls.uid = cls.ctx.make_user('d08atomic')

    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None, None, None)

    def setUp(self):
        c = self.db.get_conn(); c.execute('DELETE FROM user_talents WHERE user_id=?', (self.uid,)); c.commit()
        self.db.update_user(self.uid, avatar_class='warrior', level=5, talent_points_spent=0, last_class_change=None)
        c.execute('UPDATE talent_progress SET high_milestone=1,earned=1 WHERE user_id=?', (self.uid,)); c.commit()

    def test_two_nodes_one_point(self):
        barrier = threading.Barrier(2); result = []; errors = []
        def run(key):
            try:
                barrier.wait(); result.append(self.db.unlock_talent(self.uid, key))
            except Exception as e: errors.append(e)
            finally: self.db.reset_connection()
        with patch.object(self.db, '_queue_cloud_econ'):
            threads = [threading.Thread(target=run, args=(key,)) for key in ('warrior_t1_skin', 'warrior_t1_rage')]
            for thread in threads: thread.start()
            for thread in threads: thread.join(30)
        self.assertFalse(errors, errors)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sum(bool(r['ok']) for r in result), 1)
        self.assertEqual(self.db.get_user(self.uid)['talent_points_spent'], 1)
        self.assertEqual(len(self.db.get_talent_state(self.uid)['unlocked']), 1)

    def test_state_exposes_authoritative_availability(self):
        state = self.db.get_talent_state(self.uid)
        first = state['tiers'][1][0]
        self.assertEqual(first['cost'], 1)
        self.assertTrue(first['can_unlock'])
        self.assertEqual(state['tiers'][2][0]['lock_reason'], 'points')
        with patch.object(self.db, '_queue_cloud_econ'):
            self.assertTrue(self.db.unlock_talent(self.uid, first['key'])['ok'])
        self.assertEqual(self.db.get_talent_state(self.uid)['tiers'][1][0]['lock_reason'], 'owned')

    def test_write_error_rolls_back_unlock_and_spend(self):
        c = self.db.get_conn()
        c.execute("CREATE TRIGGER d08_fail BEFORE UPDATE OF talent_points_spent ON users BEGIN SELECT RAISE(ABORT, 'injected'); END")
        c.commit()
        try:
            with self.assertRaises(Exception): self.db.unlock_talent(self.uid, 'warrior_t1_skin')
            self.assertEqual(self.db.get_user(self.uid)['talent_points_spent'], 0)
            self.assertNotIn('warrior_t1_skin', self.db.get_talent_state(self.uid)['unlocked'])
        finally:
            c.execute('DROP TRIGGER d08_fail'); c.commit()

    def test_linked_unlock_stays_local_and_old_jobs_are_preserved(self):
        self.db.save_cloud_user_link(self.uid, 'd08-cloud-atomic', 'd08@example.invalid')
        try:
            self.db.enqueue_sync(self.uid, 'talent_unlock', 'old', 'unlock', {'talent_key':'old'})
            self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t1_skin')['ok'])
            c = self.db.get_conn()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sync_queue WHERE local_user_id=? AND entity_type='talent_unlock'", (self.uid,)).fetchone()[0], 1)
            self.assertFalse(any(job['entity_type']=='talent_unlock' for job in self.db.get_pending_sync_jobs(self.uid)))
            self.assertFalse(self.db.apply_cloud_talents(self.uid, {'talents':['mage_t1_mana']})['ok'])
            self.assertNotIn('mage_t1_mana', self.db.get_talent_state(self.uid)['unlocked'])
        finally:
            c = self.db.get_conn(); c.execute('DELETE FROM sync_queue WHERE local_user_id=?', (self.uid,))
            c.execute('DELETE FROM cloud_user_links WHERE local_user_id=?', (self.uid,)); c.commit()

    def test_class_reset_confirmation_cooldown_and_no_farming(self):
        self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t1_skin')['ok'])
        self.db.update_user(self.uid, level=30)
        self.assertFalse(self.db.change_class(self.uid, 'mage')['ok'])
        self.assertIn('warrior_t1_skin', self.db.get_talent_state(self.uid)['unlocked'])
        self.assertTrue(self.db.change_class(self.uid, 'mage', confirmed=True)['ok'])
        state=self.db.get_talent_state(self.uid)
        self.assertEqual(state['points'],0); self.assertFalse(state['unlocked'])
        self.assertFalse(self.db.change_class(self.uid, 'rogue', confirmed=True)['ok'])
        self.db.update_user(self.uid, level=1)
        self.db.update_user(self.uid, level=30)
        self.assertEqual(self.db.get_talent_state(self.uid)['points'],0)
        self.db.update_user(self.uid, level=35)
        self.assertEqual(self.db.get_talent_state(self.uid)['points'],1)
        self.assertTrue(self.db.change_class(self.uid, 'mage')['unchanged'])
        self.assertEqual(self.db.get_talent_state(self.uid)['points'],1)

    def test_progression_costs_and_prerequisites(self):
        self.db.update_user(self.uid, level=30)
        with patch.object(self.db, '_queue_cloud_econ'):
            self.assertFalse(self.db.unlock_talent(self.uid, 'warrior_t2_chest')['ok'])
            self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t1_skin')['ok'])
            self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t2_chest')['ok'])
            self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t3_jugg')['ok'])
        self.assertEqual(self.db.get_user(self.uid)['talent_points_spent'],6)
        self.assertEqual(self.db.get_talent_state(self.uid)['points'],0)

    def test_legacy_migration_keeps_unlocks_and_balance_idempotent(self):
        c = self.db.get_conn()
        c.execute("INSERT INTO user_talents(user_id,talent_key) VALUES(?,?)", (self.uid,'warrior_t1_skin'))
        self.db.update_user(self.uid, level=30, talent_points_spent=1)
        c.execute('DROP TRIGGER d08_talent_user_insert'); c.execute('DROP TRIGGER d08_talent_level_update')
        c.execute('DROP TABLE talent_progress'); c.commit()
        self.db.init_db(); self.db.init_db()
        state=self.db.get_talent_state(self.uid)
        self.assertEqual(state['points'],5)
        self.assertIn('warrior_t1_skin', state['unlocked'])
        self.assertEqual(state['earned'],6)

    def test_class_reset_rolls_back_on_failure(self):
        self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t1_skin')['ok'])
        c=self.db.get_conn()
        c.execute("CREATE TRIGGER d08_reset_fail BEFORE UPDATE OF avatar_class ON users BEGIN SELECT RAISE(ABORT, 'reset failure'); END")
        c.commit()
        try:
            with self.assertRaises(Exception): self.db.change_class(self.uid,'mage',confirmed=True)
            state=self.db.get_talent_state(self.uid)
            self.assertEqual(state['class'],'warrior')
            self.assertIn('warrior_t1_skin',state['unlocked'])
            self.assertEqual(self.db.get_user(self.uid)['talent_points_spent'],1)
        finally:
            c.execute('DROP TRIGGER d08_reset_fail');c.commit()

    def test_old_cloud_profile_cannot_overwrite_local_class(self):
        self.db.save_cloud_user_link(self.uid, 'd08-profile', 'd08-profile@example.invalid')
        c=self.db.get_conn();c.execute('UPDATE users SET cloud_user_id=? WHERE id=?',('d08-profile', self.uid));c.commit()
        try:
            self.db.upsert_cloud_profile('d08-profile', {'avatar_class':'mage','username':'test'})
            self.assertEqual(self.db.get_user(self.uid)['avatar_class'], 'warrior')
        finally:
            c.execute('DELETE FROM cloud_user_links WHERE local_user_id=?',(self.uid,))
            c.execute('UPDATE users SET cloud_user_id=NULL WHERE id=?',(self.uid,));c.commit()

    def test_invalid_and_duplicate_do_not_spend(self):
        self.assertFalse(self.db.unlock_talent(self.uid, 'mage_t1_mana')['ok'])
        with patch.object(self.db, '_queue_cloud_econ'):
            self.assertTrue(self.db.unlock_talent(self.uid, 'warrior_t1_skin')['ok'])
            self.assertFalse(self.db.unlock_talent(self.uid, 'warrior_t1_skin')['ok'])
        self.assertEqual(self.db.get_user(self.uid)['talent_points_spent'], 1)

if __name__ == '__main__': unittest.main()
