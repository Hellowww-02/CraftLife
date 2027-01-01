"""D08 class change requires explicit consent through the desktop API."""
import json
import unittest
import urllib.request
from tests.harness import LiveApiServer

class TalentApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LiveApiServer('d08-api'); cls.server.__enter__()
        cls.db = cls.server.db; cls.uid = cls.server.uid

    @classmethod
    def tearDownClass(cls): cls.server.__exit__(None,None,None)

    def post(self, path, body):
        req=urllib.request.Request(self.server.base+path, data=json.dumps(body).encode(),
            headers={'Content-Type':'application/json'}, method='POST')
        with urllib.request.urlopen(req, timeout=15) as response: return json.load(response)

    def test_confirmation_and_local_progress(self):
        self.db.update_user(self.uid,level=10)
        self.assertTrue(self.db.unlock_talent(self.uid,'warrior_t1_skin')['ok'])
        result=self.post('/api/profile/class',{'class':'mage'})['result']
        self.assertFalse(result['ok'])
        self.assertIn('warrior_t1_skin',self.db.get_talent_state(self.uid)['unlocked'])
        result=self.post('/api/profile/class',{'class':'mage','confirmTalentForfeit':True})['result']
        self.assertTrue(result['ok'])
        state=self.db.get_talent_state(self.uid)
        self.assertEqual(state['class'],'mage'); self.assertFalse(state['unlocked']); self.assertEqual(state['points'],0)
        self.assertFalse(self.post('/api/profile/class',{'class':'rogue','confirmTalentForfeit':True})['result']['ok'])

if __name__=='__main__':unittest.main()
