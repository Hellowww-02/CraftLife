"""Display-only precision and active-pet contributions in an isolated DB."""
import unittest
from tests.harness import TempDatabase

class ActiveBuffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('d05buffs')

    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None, None, None)

    def setUp(self):
        conn = self.db.get_conn()
        conn.execute('DELETE FROM user_pets WHERE user_id=?', (self.uid,))
        conn.execute('DELETE FROM inventory WHERE user_id=?', (self.uid,))
        conn.execute('DELETE FROM user_talents WHERE user_id=?', (self.uid,))
        conn.execute("UPDATE users SET guild_id=NULL, class_passive_buffs='{}', skill_buff_data='{}', rebirth_count=0 WHERE id=?", (self.uid,))
        conn.commit()
        self.db.update_user(self.uid, language='en')
        self.db.recalculate_all_buffs(self.uid)

    def test_formatting_at_most_three_decimals_and_no_negative_zero(self):
        f = self.db.format_buff_number
        self.assertEqual(f(1.23456, 'en'), '1.235')
        self.assertEqual(f(1.2, 'id'), '1,2')
        self.assertEqual(f(-0.0001, 'en'), '0')
        self.assertEqual(f(1000, 'en'), '1000')
        self.assertEqual(f(1.00000000001, 'en'), '1')

    def test_every_active_pet_uses_scaled_actual_bonus(self):
        conn = self.db.get_conn()
        conn.execute("INSERT INTO user_pets(user_id,pet_id,level,is_active) VALUES(?,?,?,1)", (self.uid,'wolf',2))
        conn.execute("INSERT INTO user_pets(user_id,pet_id,level,is_active) VALUES(?,?,?,1)", (self.uid,'parrot',3))
        conn.execute("INSERT INTO user_pets(user_id,pet_id,level,is_active) VALUES(?,?,?,0)", (self.uid,'cat',1))
        conn.commit(); self.db.recalculate_all_buffs(self.uid)
        items = self.db.get_active_buffs_structured(self.uid)
        pets = [b for b in items if b['key'] == 'buff_pet']
        self.assertEqual([p['name'] for p in pets], ['Wolf', 'Parrot'])
        self.assertIn('5.25% XP', pets[0]['bonus'])
        self.assertIn('4.4% Gold', pets[1]['bonus'])
        legacy = self.db.get_all_active_buffs(self.uid)
        self.assertTrue(any('Wolf' in label and '5.25' in label for label in legacy))
        self.assertTrue(any('Parrot' in label for label in legacy))

    def test_indonesian_names_and_decimal_separator(self):
        self.db.update_user(self.uid, language='id')
        conn = self.db.get_conn()
        conn.execute("INSERT INTO user_pets(user_id,pet_id,level,is_active) VALUES(?,?,?,1)", (self.uid,'wolf',2))
        conn.commit(); self.db.recalculate_all_buffs(self.uid)
        pets = [b for b in self.db.get_active_buffs_structured(self.uid) if b['key'] == 'buff_pet']
        self.assertEqual(pets[0]['name'], 'Serigala')
        self.assertIn('5,25% XP', pets[0]['bonus'])
        self.assertIn('Serigala', ' '.join(self.db.get_all_active_buffs(self.uid)))

    def test_sources_derive_from_active_equipment_talents_guild_and_class(self):
        conn = self.db.get_conn()
        gid = conn.execute("INSERT INTO guilds(name,buff_xp,buff_gold,buff_damage,crit_chance) VALUES('D05',2.5,1,3,4)").lastrowid
        conn.execute("UPDATE users SET guild_id=?, class_passive_buffs=? WHERE id=?", (gid, '{"xp_multiplier":1.08}', self.uid))
        conn.execute("INSERT INTO inventory(user_id,item_id,item_type,equipped,enchant_level) VALUES(?,?,?,?,?)", (self.uid,'iron_sword','weapon',1,1))
        conn.execute("INSERT INTO inventory(user_id,item_id,item_type,equipped,enchant_level) VALUES(?,?,?,?,?)", (self.uid,'diamond_sword','weapon',0,0))
        conn.execute("INSERT INTO user_talents(user_id,talent_key) VALUES(?,?)", (self.uid,'mage_t1_mind'))
        conn.commit(); self.db.recalculate_all_buffs(self.uid)
        items = self.db.get_active_buffs_structured(self.uid)
        equipment = [x for x in items if x['key'] == 'd05_source_equipment']
        self.assertEqual(len(equipment), 1)
        self.assertEqual(equipment[0]['name'], 'Iron Sword')
        self.assertIn('8.96% Critical', equipment[0]['bonus'])
        self.assertTrue(any(x['key'] == 'd05_source_talent' and '6% XP' in x['bonus'] for x in items))
        self.assertTrue(any(x['key'] == 'd05_source_class_xp' and x['value'] == '8' for x in items))
        self.assertTrue(any(x['key'] == 'buff_guild_xp' and x['value'] == '2.5' for x in items))
        aggregate = next(x for x in items if x['key'] == 'buff_xp_multiplier')
        self.assertEqual(aggregate['section'], 'total')
        self.assertEqual(aggregate['value'], '1.165')
        self.assertTrue(all(x['section'] == 'detail' for x in equipment))
        self.assertTrue(any(x.startswith('Detail:') for x in self.db.get_all_active_buffs(self.uid)))

    def test_temporary_skill_uses_actual_multiplier_and_count(self):
        self.db.set_skill_buffs(self.uid, {'xp_multiplier': 1.12555, 'xp_remaining': 2,
                                          'gold_multiplier': 1.23456, 'gold_remaining': 3})
        items = self.db.get_active_buffs_structured(self.uid)
        values = {x['key']: x for x in items}
        self.assertEqual(values['d05_skill_xp']['value'], '12.555')
        self.assertEqual(values['d05_skill_xp']['remaining'], 2)
        self.assertEqual(values['d05_skill_gold']['value'], '23.456')
        self.assertEqual(values['d05_skill_gold']['section'], 'detail')

    def test_display_does_not_change_game_stat(self):
        self.db.update_user(self.uid, xp_multiplier=1.23456, boss_damage_bonus=2.34567)
        before = self.db.get_user(self.uid)
        items = self.db.get_active_buffs_structured(self.uid)
        values = {v['key']: v.get('value') for v in items}
        self.assertEqual(values['buff_xp_multiplier'], '1.235')
        self.assertEqual(values['buff_boss_damage'], '2.346')
        self.assertEqual(self.db.get_user(self.uid)['xp_multiplier'], before['xp_multiplier'])
        self.assertEqual(self.db.get_user(self.uid)['boss_damage_bonus'], before['boss_damage_bonus'])
