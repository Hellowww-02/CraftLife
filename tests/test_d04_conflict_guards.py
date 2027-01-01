"""D04 regression guards, with cloud calls simulated (not a two-device test)."""
import json
import unittest
from unittest.mock import MagicMock, patch
import sync_service


class ConflictGuardTests(unittest.TestCase):
    def setUp(self):
        self.svc = sync_service.CloudSyncService()
        self.svc.cloud = MagicMock()
        self.svc.ensure_session = MagicMock(return_value=True)
        self.state = {'conflict_status': 'needs_resolution', 'remote_revision': 7,
                      'last_local_hash': 'local-a', 'remote_hash': 'remote-a',
                      'remote_payload': {'tables': {}}}

    def test_rejects_choice_from_old_ui_without_fetch_or_write(self):
        with patch.object(sync_service.db, 'get_cloud_personal_sync_state', return_value=self.state), \
             patch.object(self.svc, '_pull_personal') as pull:
            result = self.svc.resolve_personal_conflict_use_cloud(1, 6, 'local-a')
        self.assertEqual(result['code'], 'cloud_conflict_stale')
        pull.assert_not_called()

    def test_rejects_remote_content_change_even_if_revision_is_same(self):
        changed = dict(self.state, remote_hash='remote-b')
        with patch.object(sync_service.db, 'get_cloud_personal_sync_state', side_effect=[self.state, changed]), \
             patch.object(self.svc, '_pull_personal', return_value={'conflict': True}), \
             patch.object(sync_service.db, 'apply_cloud_personal_snapshot') as apply:
            result = self.svc.resolve_personal_conflict_use_cloud(1, 7, 'local-a')
        self.assertEqual(result['code'], 'cloud_conflict_stale')
        apply.assert_not_called()

    def test_failed_recheck_does_not_apply(self):
        with patch.object(sync_service.db, 'get_cloud_personal_sync_state', return_value=self.state), \
             patch.object(self.svc, '_pull_personal', side_effect=RuntimeError('offline')), \
             patch.object(sync_service.db, 'apply_cloud_personal_snapshot') as apply:
            result = self.svc.resolve_personal_conflict_use_cloud(1, 7, 'local-a')
        self.assertEqual(result['code'], 'cloud_conflict_recheck_failed')
        apply.assert_not_called()

    def test_pending_keep_local_reopens_conflict_when_cloud_changes(self):
        state = dict(self.state, conflict_status='keep_local_pending')
        local = {'tables': {'habits': [{'name': 'local'}]}}
        remote = {'tables': {'habits': [{'name': 'remote'}]}}
        self.svc.cloud.get_personal_snapshots.return_value = [
            {'document_key': 'tracker_v1', 'revision': 8, 'payload': remote}]
        with patch.object(sync_service.db, 'get_cloud_personal_sync_state', return_value=state), \
             patch.object(sync_service.db, 'build_cloud_personal_snapshot', return_value=local), \
             patch.object(sync_service.db, 'record_cloud_personal_conflict') as record, \
             patch.object(sync_service.db, 'apply_cloud_personal_snapshot') as apply:
            result = self.svc._pull_personal(1)
        self.assertTrue(result['conflict'])
        record.assert_called_once()
        apply.assert_not_called()

    def test_multipart_never_uses_unchanged_manifest_shortcut(self):
        state = dict(self.state, conflict_status='none')
        self.svc.cloud.get_personal_snapshot_metadata.return_value = [
            {'document_key': 'tracker_v1/part/000', 'revision': 7}]
        self.svc.cloud.get_personal_snapshots.return_value = []
        with patch.object(sync_service.db, 'get_cloud_personal_sync_state', return_value=state):
            self.svc._pull_personal(1)
        self.svc.cloud.get_personal_snapshots.assert_called_once()
        self.svc.cloud.get_personal_snapshot_versions.assert_not_called()

    def test_same_revision_with_changed_hash_does_not_skip_fetch(self):
        state = dict(self.state, conflict_status='none')
        self.svc.cloud.get_personal_snapshot_metadata.return_value = [
            {'document_key': 'tracker_v1', 'revision': 7, 'content_hash': 'other'}]
        self.svc.cloud.get_personal_snapshots.return_value = []
        with patch.object(sync_service.db, 'get_cloud_personal_sync_state', return_value=state):
            self.svc._pull_personal(1)
        self.svc.cloud.get_personal_snapshots.assert_called_once()

    def test_pending_snapshot_not_sent_while_conflict(self):
        job = {'id': 1, 'entity_type': 'personal_snapshot', 'operation': 'upsert', 'payload': json.dumps({})}
        with patch.object(sync_service.db, 'get_pending_sync_jobs', return_value=[job]), \
             patch.object(sync_service.db, 'get_cloud_personal_sync_state', return_value=self.state), \
             patch.object(sync_service.db, 'mark_sync_job_done') as done:
            self.svc._process_queue(1)
        self.svc.cloud.upsert_personal_snapshot.assert_not_called()
        done.assert_not_called()

    def test_incomplete_multipart_pauses_pending_snapshot(self):
        job = {'id': 1, 'entity_type': 'personal_snapshot', 'operation': 'upsert', 'payload': '{}'}
        with patch.object(sync_service.db, 'get_pending_sync_jobs', return_value=[job]), \
             patch.object(sync_service.db, 'mark_sync_job_done') as done:
            self.svc._process_queue(1, pause_personal=True)
        self.svc.cloud.upsert_personal_snapshot.assert_not_called()
        done.assert_not_called()

if __name__ == '__main__':
    unittest.main()
