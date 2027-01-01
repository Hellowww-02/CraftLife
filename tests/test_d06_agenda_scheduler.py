"""D06 local calendar scheduling, API and portable backup tests."""
import copy
import importlib
import unittest
import uuid
from datetime import datetime
from unittest import mock
from tests.harness import TempDatabase


class AgendaWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('d06workflow')
        cls.api = importlib.reload(importlib.import_module('life_api'))
        cls.scheduler = importlib.import_module('agenda_scheduler')

    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None, None, None)

    def setUp(self):
        self.db.get_conn().execute('DELETE FROM calendar_agenda_items WHERE user_id=?', (self.uid,))
        self.db.get_conn().commit()

    def test_api_retry_edit_completion_and_delete(self):
        key = str(uuid.uuid4())
        body = {'id': key, 'date': '2030-02-01', 'title': 'Meeting', 'time': '09:30', 'reminder': True}
        for _ in range(2):
            result = self.api.handle_post('/api/calendar/agenda/save', self.uid, body, [])
            self.assertTrue(result['result']['ok'])
        listing = self.api.handle_get('/api/calendar/agenda', self.uid, {'date': ['2030-02-01']})
        self.assertEqual(len(listing['items']), 1)
        body['completed'] = True
        self.api.handle_post('/api/calendar/agenda/save', self.uid, body, [])
        self.assertEqual(self.db.list_calendar_agenda(self.uid, body['date'])[0]['completed'], 1)
        self.api.handle_post('/api/calendar/agenda/delete', self.uid, {'id': key}, [])
        self.assertEqual(self.db.list_calendar_agenda(self.uid, body['date']), [])

    def test_notification_retry_dedup_and_expiry(self):
        key = str(uuid.uuid4()); day = '2030-02-01'
        self.db.save_calendar_agenda(self.uid, key, day, 'Meeting', 'Work', '09:00', False, True)
        now = datetime(2030, 2, 1, 9, 1)
        calls=[]
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path, now, lambda *x: False), 0)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path, now, lambda *x: calls.append(x) or True), 1)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path, now, lambda *x: calls.append(x) or True), 0)
        self.assertEqual(calls, [('Meeting','Work')])
        old = str(uuid.uuid4())
        self.db.save_calendar_agenda(self.uid, old, '2030-01-28', 'Missed', '', '09:00', False, True)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path, now, lambda *x: calls.append(x) or True), 0)
        self.assertEqual(self.db.list_calendar_agenda(self.uid, '2030-01-28')[0]['reminder_delivered_at'], 'expired')
        self.assertEqual(len(calls), 1)

    def test_backup_import_and_old_snapshot_preserves_agenda(self):
        key = str(uuid.uuid4())
        self.db.save_calendar_agenda(self.uid, key, '2031-01-01', 'Local agenda')
        backup = self.db.export_tracker_data(self.uid)
        self.assertEqual(backup['local_calendar_agenda'][0]['title'], 'Local agenda')
        self.assertNotIn('local_calendar_agenda', self.db.build_cloud_personal_snapshot(self.uid))
        old_backup = copy.deepcopy(backup); old_backup.pop('local_calendar_agenda')
        self.db.import_tracker_data(self.uid, old_backup)
        self.assertEqual(self.db.list_calendar_agenda(self.uid, '2031-01-01')[0]['title'], 'Local agenda')
        self.db.delete_calendar_agenda(self.uid, key)
        self.db.import_tracker_data(self.uid, backup)
        self.assertEqual(self.db.list_calendar_agenda(self.uid, '2031-01-01')[0]['title'], 'Local agenda')

    def test_test_notification_api_requires_opt_in(self):
        with mock.patch.object(self.scheduler, 'scheduler_status', return_value={'enabled':False}), \
             mock.patch.object(self.scheduler, 'notify_windows') as notify:
            result = self.api.handle_post('/api/calendar/agenda/scheduler/test', self.uid, {}, [])
            self.assertFalse(result['result']['ok'])
            notify.assert_not_called()
        with mock.patch.object(self.scheduler, 'scheduler_status', return_value={'enabled':True}), \
             mock.patch.object(self.scheduler, 'notify_windows', return_value=True) as notify:
            result = self.api.handle_post('/api/calendar/agenda/scheduler/test', self.uid, {}, [])
            self.assertTrue(result['result']['ok'])
            notify.assert_called_once()

    def test_scheduler_install_remove_and_failure(self):
        from types import SimpleNamespace
        with mock.patch.object(self.scheduler.sys, 'platform', 'win32'), \
             mock.patch.object(self.scheduler.sys, 'frozen', True, create=True), \
             mock.patch.object(self.scheduler.sys, 'executable', r'C:\CraftLife\CraftLife.exe'), \
             mock.patch.object(self.scheduler, 'register_notification_shortcut', return_value=True), \
             mock.patch.object(self.scheduler, 'remove_notification_shortcut', return_value=True), \
             mock.patch.object(self.scheduler, '_run', return_value=SimpleNamespace(returncode=0)) as run:
            result = self.scheduler.configure_scheduler(True)
            self.assertTrue(result['ok'])
            self.assertIn('/Create', run.call_args_list[0].args[0])
            self.assertIn('/Run', run.call_args_list[1].args[0])
            self.assertIn('/SC', run.call_args_list[0].args[0])
            self.assertTrue(self.scheduler.configure_scheduler(False)['ok'])
            self.assertIn('/Delete', run.call_args_list[-1].args[0])
        with mock.patch.object(self.scheduler.sys, 'platform', 'win32'), \
             mock.patch.object(self.scheduler.sys, 'frozen', True, create=True), \
             mock.patch.object(self.scheduler, 'register_notification_shortcut', return_value=True), \
             mock.patch.object(self.scheduler, '_run', return_value=SimpleNamespace(returncode=5)):
            self.assertFalse(self.scheduler.configure_scheduler(True)['ok'])

    def test_python_mode_and_registered_identity(self):
        from types import SimpleNamespace
        with mock.patch.object(self.scheduler.sys, 'platform', 'win32'), \
             mock.patch.object(self.scheduler.sys, 'frozen', False, create=True), \
             mock.patch.object(self.scheduler, 'register_notification_shortcut', return_value=True) as shortcut, \
             mock.patch.object(self.scheduler, '_run', return_value=SimpleNamespace(returncode=0)) as run:
            self.assertTrue(self.scheduler.configure_scheduler(True)['ok'])
            command = run.call_args_list[0].args[0]
            self.assertIn('--d06-agenda-worker', command[command.index('/TR')+1])
            self.assertIn('MainPyQt6.py', command[command.index('/TR')+1])
            self.assertIn('MainPyQt6.py', shortcut.call_args.args[1])
        with mock.patch.object(self.scheduler.sys, 'platform', 'win32'), \
             mock.patch.object(self.scheduler, 'register_notification_shortcut', return_value=False), \
             mock.patch.object(self.scheduler, '_run') as run:
            self.assertEqual(self.scheduler.configure_scheduler(True)['code'], 'notification_registration_failed')
            run.assert_not_called()

    def test_toast_escapes_user_data_and_uses_registered_identity(self):
        import base64
        from types import SimpleNamespace
        with mock.patch.object(self.scheduler, '_run', return_value=SimpleNamespace(returncode=0)) as run:
            self.assertTrue(self.scheduler.notify_windows('Hello <script>', 'Line & quote'))
            cmd = run.call_args.args[0]
            decoded = base64.b64decode(cmd[-1]).decode('utf-16le')
            self.assertIn(self.scheduler.APP_ID, decoded)
            self.assertIn('CreateTextNode', decoded)
            self.assertNotIn('Hello <script>', decoded)

    def test_completion_and_reschedule(self):
        key = str(uuid.uuid4())
        now = datetime(2030,2,1,9,30)
        self.db.save_calendar_agenda(self.uid,key,'2030-02-01','Task','','09:00',True,True)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path,now,lambda *a:True),0)
        self.db.save_calendar_agenda(self.uid,key,'2030-02-01','Task','','09:00',False,True)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path,now,lambda *a:True),1)
        self.db.save_calendar_agenda(self.uid,key,'2030-02-01','Task','','10:00',False,True)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path,now,lambda *a:True),0)
        self.assertEqual(self.scheduler.process_due(self.ctx.db_path,datetime(2030,2,1,10,0),lambda *a:True),1)

    def test_scheduler_not_available_off_windows(self):
        with mock.patch.object(self.scheduler.sys, 'platform', 'linux'):
            self.assertFalse(self.scheduler.configure_scheduler(True)['ok'])
            self.assertFalse(self.scheduler.scheduler_status()['available'])


if __name__ == '__main__': unittest.main()
