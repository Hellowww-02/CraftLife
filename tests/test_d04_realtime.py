"""Simulated realtime reconnect; no remote service or credentials are used."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import cloud_service

class RealtimeTest(unittest.TestCase):
    def test_reconnect_reuses_current_access_token_without_refresh_rotation(self):
        connected = threading.Event()
        reconciled = threading.Event()
        tokens = []
        clients = []
        class Realtime:
            def __init__(self): self.is_connected = True
            async def set_auth(self, token): tokens.append(token)
        class Channel:
            is_joined = True
            def on_postgres_changes(self, *args, **kwargs): return self
            async def subscribe(self, callback): callback('SUBSCRIBED', None); connected.set(); return self
        class AsyncClient:
            def __init__(self): self.realtime = Realtime(); self.auth = MagicMock()
            def channel(self, name): return Channel()
            async def remove_channel(self, channel): pass
        async def create(*args):
            client = AsyncClient(); clients.append(client); return client
        config = SimpleNamespace(configured=True, url='https://example.invalid', publishable_key='dummy')
        service = cloud_service.CloudService(config)
        service.client = MagicMock()
        service.current_cloud_user_id = 'cloud-test'
        current = {'value':'access-one'}
        service.client.auth.get_session.side_effect = lambda: {'access_token':current['value'], 'refresh_token':'dummy'}
        def cb(table, payload):
            if table == 'reconnected': reconciled.set()
        with patch.object(cloud_service, 'acreate_client', create), patch.object(cloud_service, 'SUPABASE_AVAILABLE', True), patch.object(cloud_service, 'RealtimePostgresChangesListenEvent', SimpleNamespace(All='all')):
            service.subscribe_social_realtime(cb)
            self.assertTrue(connected.wait(3))
            self.assertTrue(reconciled.wait(3))
            self.assertEqual(tokens[0], 'access-one')
            current['value'] = 'access-two'
            clients[0].realtime.is_connected = False
            # Connected event is raised by the second subscription too.
            connected.clear()
            self.assertTrue(connected.wait(4), 'reconnect did not occur')
            self.assertIn('access-two', tokens)
            self.assertFalse(clients[0].auth.set_session.called)
            service.unsubscribe_realtime()
            self.assertFalse(service.status()['realtime_connected'])

class LegacyJoinTimingTest(unittest.TestCase):
    def test_early_subscribe_return_waits_for_actual_join(self):
        import asyncio
        reached = threading.Event()
        reconciled = threading.Event()
        holder = {}
        class Channel:
            is_joined = False
            def on_postgres_changes(self, *args, **kwargs): return self
            async def subscribe(self, callback):
                async def acknowledge():
                    await asyncio.sleep(.15)
                    self.is_joined = True
                    callback('SUBSCRIBED', None)
                asyncio.create_task(acknowledge())
                reached.set()
                return self
        class RT:
            is_connected = True
            async def set_auth(self, token): pass
        class Client:
            def __init__(self): self.realtime = RT(); self.channel_obj = Channel(); holder['client'] = self
            def channel(self, name): return self.channel_obj
            async def remove_channel(self, channel): pass
        async def create(*args): return Client()
        svc = cloud_service.CloudService(SimpleNamespace(configured=True, url='https://example.invalid', publishable_key='dummy'))
        svc.client = MagicMock(); svc.current_cloud_user_id = 'test'
        svc.client.auth.get_session.return_value = {'access_token':'fake'}
        svc.last_error = 'cloud_realtime_unavailable'
        with patch.object(cloud_service, 'acreate_client', create), patch.object(cloud_service, 'SUPABASE_AVAILABLE', True), \
             patch.object(cloud_service, 'RealtimePostgresChangesListenEvent', SimpleNamespace(All='all')):
            svc.subscribe_social_realtime(lambda table, payload: reconciled.set() if table == 'reconnected' else None)
            self.assertTrue(reached.wait(2))
            self.assertFalse(svc.status()['realtime_connected'])
            self.assertTrue(reconciled.wait(3))
            self.assertTrue(svc.status()['realtime_connected'])
            self.assertEqual(svc.last_error, '')
            svc.unsubscribe_realtime()

if __name__ == '__main__': unittest.main()
