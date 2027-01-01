"""Desktop standalone reminder worker and application lease coordination."""
import importlib
import threading
import unittest
from datetime import datetime, timedelta
from tests.harness import TempDatabase


class StandaloneReminderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('d06standalone')
        cls.s = importlib.import_module('agenda_scheduler')
        cls.api = importlib.reload(importlib.import_module('life_api'))

    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None,None,None)

    def setUp(self):
        conn = self.db.get_conn()
        conn.execute('DELETE FROM reminder_delivery_leases')
        conn.execute('DELETE FROM reminders WHERE user_id=?', (self.uid,)); conn.commit()
        self.now = datetime.now().replace(microsecond=0)
        when = (self.now - timedelta(minutes=1)).strftime('%Y-%m-%d %H:%M:%S')
        self.rid = self.db.add_reminder(self.uid, 'Existing reminder', 'Description', when)['reminder_id']

    def test_worker_sends_standalone_and_retries_failure(self):
        calls = []
        self.assertEqual(self.s.process_standalone_reminders(self.ctx.db_path,self.now,lambda *x:False),0)
        self.assertEqual(self.db.get_reminder(self.rid,self.uid)['triggered'],0)
        self.assertEqual(self.s.process_standalone_reminders(self.ctx.db_path,self.now,lambda *x:calls.append(x) or True),1)
        self.assertEqual(self.db.get_reminder(self.rid,self.uid)['triggered'],1)
        self.assertEqual(self.s.process_standalone_reminders(self.ctx.db_path,self.now,lambda *x:True),0)
        self.assertEqual(calls,[('Existing reminder','Description')])

    def test_ui_claim_blocks_worker_then_finish(self):
        rows = self.s.claim_standalone_reminders(self.ctx.db_path,self.uid,self.now)
        self.assertEqual(len(rows),1)
        self.assertEqual(self.s.process_standalone_reminders(self.ctx.db_path,self.now,lambda *x:True),0)
        self.assertTrue(self.s.renew_standalone_lease(self.ctx.db_path,self.uid,self.rid,rows[0]['lease_token'],self.now))
        self.assertFalse(self.s.finish_standalone_reminder(self.ctx.db_path,self.uid,self.rid,'wrong'))
        self.assertTrue(self.s.finish_standalone_reminder(self.ctx.db_path,self.uid,self.rid,rows[0]['lease_token']))
        self.assertEqual(self.db.get_reminder(self.rid,self.uid)['triggered'],1)

    def test_expired_lease_recovers_after_ui_crash(self):
        one = self.s.claim_standalone_reminders(self.ctx.db_path,self.uid,self.now)
        self.assertEqual(self.s.claim_standalone_reminders(self.ctx.db_path,self.uid,self.now+timedelta(seconds=30)),[])
        two = self.s.claim_standalone_reminders(self.ctx.db_path,self.uid,self.now+timedelta(seconds=91))
        self.assertEqual(len(two),1)
        self.assertNotEqual(one[0]['lease_token'],two[0]['lease_token'])
        self.assertFalse(self.s.finish_standalone_reminder(self.ctx.db_path,self.uid,self.rid,one[0]['lease_token']))

    def test_background_coalesces_missed_repetitions(self):
        old = (self.now - timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')
        self.db.update_reminder(self.rid,self.uid,repeat_type='daily',reminder_datetime=old)
        calls=[]
        self.assertEqual(self.s.process_standalone_reminders(self.ctx.db_path,self.now,lambda *x:calls.append(x) or True),1)
        reminder = self.db.get_reminder(self.rid,self.uid)
        self.assertGreater(reminder['reminder_datetime'], self.now.strftime('%Y-%m-%d %H:%M:%S'))
        self.assertEqual(len(calls),1)
        self.assertEqual(self.s.process_standalone_reminders(self.ctx.db_path,self.now,lambda *x:True),0)

    def test_two_competing_consumers_only_one_claims(self):
        results=[]; barrier=threading.Barrier(2)
        def take():
            barrier.wait(); results.append(self.s.claim_standalone_reminders(self.ctx.db_path,self.uid,self.now))
        threads=[threading.Thread(target=take) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(sorted(map(len,results)),[0,1])

    def test_existing_repeat_advances_and_ui_api_acknowledges(self):
        self.db.update_reminder(self.rid,self.uid,repeat_type='daily')
        original = self.db.get_reminder(self.rid,self.uid)['reminder_datetime']
        res = self.api.handle_get('/api/reminders/due',self.uid)
        self.assertEqual(len(res['due']),1)
        token=res['due'][0]['leaseToken']
        result = self.api.handle_post(f'/api/reminders/{self.rid}/trigger',self.uid,
             {'leaseToken':token},['api','reminders',str(self.rid),'trigger'])
        self.assertTrue(result['result']['ok'])
        self.assertEqual(self.db.get_reminder(self.rid,self.uid)['reminder_datetime'],self.db.get_next_reminder_datetime(original,'daily','',None))
        self.assertFalse(self.s.finish_standalone_reminder(self.ctx.db_path,self.uid,self.rid,token))


if __name__ == '__main__': unittest.main()
