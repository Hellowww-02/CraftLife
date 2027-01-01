"""Cloud-account identity and secure-store failure tests, with no real credentials."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from tests.harness import TempDatabase
import cloud_service
import sync_service
import cloud_api

class CloudSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('d04owner')
        cls.db.save_cloud_user_link(cls.uid, 'cloud-owner', 'owner@example.invalid')

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        self.service = cloud_service.CloudService()
        self.client = MagicMock()
        self.service._require_client = lambda: self.client
        self.service.client = self.client
        self.db.save_cloud_user_link(self.uid, 'cloud-owner', 'owner@example.invalid')
        self.ring = MagicMock()
        self.ring.get_password.return_value = 'fake-refresh-token'
        self.patches = [patch.object(cloud_service, '_secure_keyring_available', return_value=True),
                        patch.object(cloud_service, 'KEYRING_AVAILABLE', True),
                        patch.object(cloud_service, 'keyring', self.ring)]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in self.patches: p.stop()

    def response(self, cloud_id='cloud-owner', token='rotated-fake'):
        return {'user': {'id': cloud_id, 'email':'owner@example.invalid'},
                'session': {'refresh_token':token}}

    def test_restore_verifies_identity_and_saves_rotated_token(self):
        self.client.auth.refresh_session.return_value = self.response()
        self.assertTrue(self.service.restore_session(self.uid))
        self.assertEqual(self.service.current_cloud_user_id, 'cloud-owner')
        self.ring.set_password.assert_called_once_with('CraftLife Supabase', f'local:{self.uid}', 'rotated-fake')

    def test_wrong_cloud_identity_rejected_without_writing_token(self):
        self.client.auth.refresh_session.return_value = self.response('other-cloud')
        self.assertFalse(self.service.restore_session(self.uid))
        self.assertIsNone(self.service.current_cloud_user_id)
        self.ring.set_password.assert_not_called()

    def test_keyring_read_failure_is_safe_and_does_not_leak_exception(self):
        self.ring.get_password.side_effect = RuntimeError('secret fake-refresh-token')
        self.assertFalse(self.service.restore_session(self.uid))
        self.assertNotIn('fake-refresh-token', self.service.last_error)
        self.client.auth.refresh_session.assert_not_called()

    def test_refresh_failure_does_not_leak_exception(self):
        self.client.auth.refresh_session.side_effect = RuntimeError('secret fake-refresh-token')
        self.assertFalse(self.service.restore_session(self.uid))
        self.assertNotIn('fake-refresh-token', self.service.last_error)

    def test_keyring_rotation_failure_keeps_current_session_but_reports_problem(self):
        self.client.auth.refresh_session.return_value = self.response()
        self.ring.set_password.side_effect = RuntimeError('secret rotated-fake')
        self.assertTrue(self.service.restore_session(self.uid))
        self.assertEqual(self.service.current_cloud_user_id, 'cloud-owner')
        self.assertEqual(self.service.last_error, 'secure_storage_unavailable')
        self.assertNotIn('rotated-fake', self.service.last_error)

    def test_login_persists_and_auth_refresh_rotates_token(self):
        auth = self.response()
        auth['user']['email_confirmed_at'] = '2026-01-01'
        with patch.object(self.service, 'upsert_profile_from_local'):
            result = self.service.link_local_account(self.uid, auth)
        self.assertEqual(result['session_persistence'], 'protected')
        callback = self.client.auth.on_auth_state_change.call_args.args[0]
        callback('TOKEN_REFRESHED', {'user': {'id':'cloud-owner'}, 'refresh_token':'another-fake-token'})
        self.ring.set_password.assert_called_with('CraftLife Supabase', f'local:{self.uid}', 'another-fake-token')
        callback('TOKEN_REFRESHED', {'user': {'id':'other-cloud'}, 'refresh_token':'wrong-fake-token'})
        self.ring.set_password.assert_called_with('CraftLife Supabase', f'local:{self.uid}', 'another-fake-token')

    def test_insecure_backend_is_never_given_token(self):
        auth = self.response(); auth['user']['email_confirmed_at'] = '2026-01-01'
        with patch.object(cloud_service, '_secure_keyring_available', return_value=False), patch.object(self.service, 'upsert_profile_from_local'):
            result = self.service.link_local_account(self.uid, auth)
        self.assertEqual(result['session_persistence'], 'unavailable')
        self.ring.set_password.assert_not_called()

    def test_signout_blocks_restore_even_if_keyring_delete_fails(self):
        self.service.current_cloud_user_id = 'cloud-owner'
        self.ring.delete_password.side_effect = RuntimeError('locked store')
        self.service.sign_out(self.uid)
        self.assertEqual(self.db.get_cloud_user_link(self.uid)['status'], 'signed_out')
        self.assertFalse(self.service.restore_session(self.uid))
        self.client.auth.refresh_session.assert_not_called()

    def test_signout_cannot_sign_out_another_cloud_identity(self):
        self.service.current_cloud_user_id = 'other-cloud'
        self.service.sign_out(self.uid)
        self.assertEqual(self.service.current_cloud_user_id, 'other-cloud')
        self.client.auth.sign_out.assert_not_called()

    def test_sync_session_rejects_different_account(self):
        svc = sync_service.CloudSyncService()
        svc.cloud = SimpleNamespace(authenticated=True, current_cloud_user_id='other-cloud')
        with patch.object(sync_service, 'db', self.db):
            self.assertFalse(svc.ensure_session(self.uid))
        svc.cloud.current_cloud_user_id = 'cloud-owner'
        with patch.object(sync_service, 'db', self.db):
            self.assertTrue(svc.ensure_session(self.uid))

    def test_public_status_never_reports_different_account_as_linked(self):
        cloud = SimpleNamespace(authenticated=True)
        svc = SimpleNamespace(cloud=cloud, cloud_status=lambda uid: {
            'link': {'cloud_user_id':'cloud-owner','email':'owner@example.invalid'},
            'cloud_user_id': 'different-cloud', 'email':'different@example.invalid',
            'authenticated':True, 'configured':True, 'realtime_connected':True})
        store = MagicMock()
        store.get_cloud_service_state.return_value = {}
        store.cloud_suspension_active.return_value = (False, '')
        with patch.object(cloud_api, 'get_sync_service', return_value=svc), patch.object(cloud_api, 'get_store', return_value=store):
            status = cloud_api.public_status(self.uid)
        self.assertFalse(status['authenticated'])
        self.assertFalse(status['linked'])
        self.assertFalse(status['realtime_connected'])
        self.assertEqual(status['email'], 'owner@example.invalid')

if __name__ == '__main__': unittest.main()

class CloudLoopTest(unittest.TestCase):
    def tearDown(self):
        cloud_api.stop_desktop_cloud_loop()

    def test_switching_users_stops_old_loop_and_starts_new(self):
        import threading
        first, second = threading.Event(), threading.Event()
        def ensure(uid):
            (first if uid == 1 else second).set()
            return False
        svc = SimpleNamespace(ensure_session=ensure)
        store = SimpleNamespace(get_cloud_user_link=lambda uid: {'cloud_user_id': str(uid)})
        cloud = MagicMock()
        with patch.object(cloud_api, 'get_sync_service', return_value=svc), patch.object(cloud_api, 'get_store', return_value=store), patch.object(cloud_api, 'get_cloud_service', return_value=cloud):
            cloud_api.start_desktop_cloud_loop(1)
            self.assertTrue(first.wait(3))
            previous_stop = cloud_api._bg_stop
            cloud_api.start_desktop_cloud_loop(2)
            self.assertTrue(second.wait(3))
            self.assertTrue(previous_stop.is_set())
            self.assertEqual(cloud_api._bg_user_id, 2)
            cloud.unsubscribe_realtime.assert_called_once()
            cloud_api.stop_desktop_cloud_loop(1)
            self.assertEqual(cloud_api._bg_user_id, 2)
            cloud_api.stop_desktop_cloud_loop(2)
            self.assertIsNone(cloud_api._bg_user_id)
