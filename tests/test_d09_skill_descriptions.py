"""D09: catalog descriptions reflect current implemented desktop behavior."""
import unittest
from tests.harness import TempDatabase

class SkillDescriptionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx=TempDatabase();cls.ctx.__enter__();cls.db=cls.ctx.db;cls.db.init_db();cls.uid=cls.ctx.make_user('d09-descriptions')

    @classmethod
    def tearDownClass(cls):cls.ctx.__exit__(None,None,None)

    def test_healer_catalog_and_hp_cap(self):
        self.assertIn('30 HP',self.db.CLASS_SKILLS['healer']['desc'])
        self.db.update_user(self.uid,avatar_class='healer',hp=90,max_hp=100,mp=25)
        self.assertTrue(self.db.use_class_skill(self.uid)['ok'])
        user=self.db.get_user(self.uid)
        self.assertEqual(user['hp'],100);self.assertEqual(user['mp'],5)

    def test_class_catalog_matches_real_passive_values(self):
        for hero, fragment in [('warrior','HP+10%'),('mage','XP+8%'),('archer','Gold+6%')]:
            self.assertIn(fragment,self.db.AVATAR_CLASSES[hero]['bonus'])
        self.assertNotIn('Streak bonus',self.db.AVATAR_CLASSES['rogue']['bonus'])

    def test_restore_mp_does_not_double_count_bonus(self):
        self.db.update_user(self.uid, max_mp=60, mp_bonus=20, mp=58)
        self.db.restore_mp(self.uid, 5)
        self.assertEqual(self.db.get_user(self.uid)['mp'], 60)

    def test_mage_and_archer_descriptions_do_not_claim_habit_only(self):
        self.assertIn('reward',self.db.CLASS_SKILLS['mage']['desc'])
        self.assertIn('reward',self.db.CLASS_SKILLS['archer']['desc'])

if __name__=='__main__':unittest.main()
