"""D09: atomic cast and preservation of legacy buff state."""
import json
import threading
import unittest
from tests.harness import TempDatabase

class SkillAtomicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx=TempDatabase();cls.ctx.__enter__();cls.db=cls.ctx.db;cls.db.init_db();cls.uid=cls.ctx.make_user('d09-atomic')
    @classmethod
    def tearDownClass(cls):cls.ctx.__exit__(None,None,None)
    def setUp(self):
        self.db.update_user(self.uid,avatar_class='mage',mp=15,hp=30,max_hp=50,is_locked=0,skill_buff_data='{}')
    def test_concurrent_casts_do_not_spend_same_mp(self):
        barrier=threading.Barrier(2);results=[];errors=[]
        def work():
            try:barrier.wait();results.append(self.db.use_class_skill(self.uid))
            except Exception as e:errors.append(str(e))
            finally:self.db.reset_connection()
        ts=[threading.Thread(target=work) for _ in range(2)]
        for t in ts:t.start()
        for t in ts:t.join(30)
        self.assertFalse(errors);self.assertTrue(all(not t.is_alive() for t in ts))
        self.assertEqual(sum(r['ok'] for r in results),1)
        self.assertEqual(self.db.get_user(self.uid)['mp'],0)
        self.assertEqual(self.db.get_skill_buffs(self.uid)['xp_remaining'],3)
    def test_invalid_json_rejects_without_spend(self):
        self.db.update_user(self.uid,skill_buff_data='{broken')
        with self.assertRaises(ValueError):self.db.use_class_skill(self.uid)
        self.assertEqual(self.db.get_user(self.uid)['mp'],15)
    def test_other_effects_survive_cast(self):
        self.db.update_user(self.uid,skill_buff_data=json.dumps({'pet_marker':42,'gold_multiplier':1.25,'gold_remaining':2}))
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        buffs=self.db.get_skill_buffs(self.uid)
        self.assertEqual(buffs['pet_marker'],42);self.assertEqual(buffs['gold_remaining'],2)
    def test_write_failure_rolls_back_charge_and_buff(self):
        c=self.db.get_conn();c.execute("CREATE TRIGGER d09_fail BEFORE UPDATE OF skill_buff_data ON users BEGIN SELECT RAISE(ABORT, 'test'); END");c.commit()
        try:
            with self.assertRaises(Exception):self.db.use_class_skill(self.uid)
            self.assertEqual(self.db.get_user(self.uid)['mp'],15)
            self.assertEqual(self.db.get_skill_buffs(self.uid),{})
        finally:c.execute('DROP TRIGGER d09_fail');c.commit()
    def test_all_classes_keep_their_existing_effects_and_costs(self):
        expected = {
            'warrior': ('shield_active', True, 10),
            'mage': ('xp_remaining', 3, 15),
            'archer': ('gold_remaining', 1, 10),
            'rogue': ('double_streak', 1, 15),
        }
        for hero,(key,value,cost) in expected.items():
            with self.subTest(hero=hero):
                self.db.update_user(self.uid,avatar_class=hero,mp=30,skill_buff_data='{}')
                self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
                self.assertEqual(self.db.get_user(self.uid)['mp'],30-cost)
                self.assertEqual(self.db.get_skill_buffs(self.uid)[key],value)
        self.db.update_user(self.uid,avatar_class='healer',mp=30,hp=25,max_hp=50)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        self.assertEqual((self.db.get_user(self.uid)['hp'],self.db.get_user(self.uid)['mp']),(50,10))

    def test_admin_skill_is_free(self):
        self.db.update_user(self.uid,is_admin=1,mp=0)
        try:
            self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
            self.assertEqual(self.db.get_user(self.uid)['mp'],0)
        finally:self.db.update_user(self.uid,is_admin=0)

    def test_same_request_replay_does_not_charge_twice(self):
        self.db.update_user(self.uid,mp=45)
        first=self.db.use_class_skill(self.uid,request_id='same-request')
        replay=self.db.use_class_skill(self.uid,request_id='same-request')
        self.assertTrue(first['ok']);self.assertTrue(replay['replay'])
        self.assertEqual(self.db.get_user(self.uid)['mp'],30)
        self.assertFalse(self.db.use_class_skill(self.uid,request_id='')['ok'])

    def test_invalid_class_and_locked_do_not_charge(self):
        self.db.update_user(self.uid,avatar_class='invalid')
        self.assertFalse(self.db.use_class_skill(self.uid)['ok'])
        self.assertEqual(self.db.get_user(self.uid)['mp'],15)
        self.db.update_user(self.uid,avatar_class='mage',is_locked=1)
        self.assertFalse(self.db.use_class_skill(self.uid)['ok'])
        self.assertEqual(self.db.get_user(self.uid)['mp'],15)

if __name__=='__main__':unittest.main()
