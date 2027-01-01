"""Forge previews are authoritative, display-only and match item rules."""
import json
import unittest
import urllib.request
from unittest.mock import patch
from tests.harness import LiveApiServer


class ForgePreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LiveApiServer('d07forge'); cls.server.__enter__()
        cls.db = cls.server.db; cls.uid = cls.server.uid

    @classmethod
    def tearDownClass(cls): cls.server.__exit__(None, None, None)

    def setUp(self):
        c = self.db.get_conn(); c.execute('DELETE FROM inventory WHERE user_id=?',(self.uid,)); c.commit()
        self.db.update_user(self.uid, xp=1000)

    def add(self, item, level=0, equipped=1):
        c=self.db.get_conn()
        rid=c.execute('INSERT INTO inventory(user_id,item_id,item_type,equipped,enchant_level) VALUES(?,?,?,?,?)',
                    (self.uid,item,self.db.SHOP_ITEMS[item]['type'],equipped,level)).lastrowid
        c.commit(); return rid

    def test_all_levels_and_costs_without_mutation(self):
        rid=self.add('iron_sword')
        for level in range(6):
            c=self.db.get_conn();c.execute('UPDATE inventory SET enchant_level=? WHERE id=?',(level,rid));c.commit()
            before=self.db.get_user(self.uid)['xp']; data=self.db.get_enchant_preview(self.uid,'iron_sword')
            self.assertTrue(data['ok']);self.assertEqual(data['level'],level);self.assertEqual(data['maxLevel'],5)
            self.assertEqual(data['cost'],None if level==5 else (level+1)*50)
            self.assertAlmostEqual(data['effects'][0]['current'],8*(1+.12*level))
            self.assertEqual(data['nextLevel'],None if level==5 else level+1)
            self.assertEqual(self.db.get_user(self.uid)['xp'],before)
            self.assertEqual(self.db.get_enchant_level(self.uid,'iron_sword'),level)

    def test_mp_integer_flag_and_special_spyglass(self):
        self.add('healers_blessing',3);p=self.db.get_enchant_preview(self.uid,'healers_blessing')
        rows={x['key']:x for x in p['effects']}
        self.assertEqual(rows['mp']['current'],int(30*1.36))
        self.assertEqual(rows['mp']['next'],int(30*1.48))
        self.add('totem',2);rev=self.db.get_enchant_preview(self.uid,'totem')['effects'][0]
        self.assertEqual((rev['kind'],rev['current'],rev['next']),('flag',True,True))
        self.add('spyglass',1); self.assertEqual(self.db.get_enchant_preview(self.uid,'spyglass')['effects'][0]['key'],'spyglass')

    def test_all_catalog_effects_mapped_and_types_correct(self):
        supported={'boss_damage','xp','gold','hp_reduction','mp','crit','block','block_strength','revive','spyglass'}
        for item, spec in self.db.SHOP_ITEMS.items():
            if spec['type']=='consumable':continue
            self.add(item,2)
            p=self.db.get_enchant_preview(self.uid,item)
            self.assertFalse(p['hasUnknownEffects'],item)
            self.assertTrue(all(row['key'] in supported for row in p['effects']),item)

    def test_invalid_unowned_insufficient_and_duplicate_row_target(self):
        self.assertFalse(self.db.get_enchant_preview(self.uid,'no-such-item')['ok'])
        self.assertFalse(self.db.get_enchant_preview(self.uid,'iron_sword')['ok'])
        self.assertFalse(self.db.get_enchant_preview(self.uid,'apple')['ok'])
        first=self.add('iron_sword',1);second=self.add('iron_sword',4)
        self.db.update_user(self.uid,xp=0)
        p=self.db.get_enchant_preview(self.uid,'iron_sword');self.assertFalse(p['canEnchant'])
        self.db.update_user(self.uid,xp=1000)
        target=self.db.get_enchant_preview(self.uid,'iron_sword')['rowId']
        with patch.object(self.db,'_queue_cloud_econ'):
            self.assertTrue(self.db.enchant_item(self.uid,'iron_sword')['ok'])
        rows=self.db.get_conn().execute('SELECT id,enchant_level FROM inventory WHERE id IN (?,?)',(first,second)).fetchall()
        self.assertEqual(dict(rows)[target],2 if target==first else 5)

    def test_http_route_and_failure(self):
        self.add('iron_sword',2)
        with urllib.request.urlopen(self.server.base+'/api/shop/enchant/preview?itemId=iron_sword',timeout=20) as res:
            data=json.load(res)
        self.assertTrue(data['ok']);self.assertEqual(data['level'],2)
        with urllib.request.urlopen(self.server.base+'/api/shop/enchant/preview?itemId=missing',timeout=20) as res:
            self.assertFalse(json.load(res)['ok'])

if __name__=='__main__':unittest.main()
