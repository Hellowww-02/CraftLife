"""D06 additive schema invariants; no notification delivery claims."""
import unittest
from tests.harness import TempDatabase


class AgendaSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase()
        cls.ctx.__enter__()
        cls.db = cls.ctx.db
        cls.db.init_db()
        cls.user = cls.ctx.make_user('d06schema')

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_migration_is_repeatable_and_preserves_daily_note_and_items(self):
        db = self.db
        db.save_calendar_note(self.user, '2030-01-01', 'Original daily text')
        conn = db.get_conn()
        conn.execute("INSERT INTO calendar_agenda_items(id,user_id,agenda_date,title) VALUES(?,?,?,?)",
                     ('test-agenda', self.user, '2030-01-01', 'Agenda'))
        conn.commit()
        db.init_db()
        conn = db.get_conn()
        self.assertEqual(db.get_calendar_note(self.user, '2030-01-01'), 'Original daily text')
        self.assertEqual(conn.execute("SELECT title FROM calendar_agenda_items WHERE id='test-agenda'").fetchone()[0], 'Agenda')
        self.assertNotIn('calendar_agenda_items', db.EXPORT_TABLES)

    def test_local_table_is_not_published_in_tracker_snapshot(self):
        snapshot = self.db.build_cloud_personal_snapshot(self.user)
        self.assertNotIn('calendar_agenda_items', snapshot['tables'])

    def test_idempotent_save_validation_order_and_user_isolation(self):
        import uuid
        db = self.db
        other = self.ctx.make_user('d06other')
        one, two = str(uuid.uuid4()), str(uuid.uuid4())
        db.save_calendar_agenda(self.user, one, '2030-02-01', 'Task', 'detail', '11:30')
        db.save_calendar_agenda(self.user, one, '2030-02-01', 'Updated', 'detail', '11:30', True)
        db.save_calendar_agenda(self.user, two, '2030-02-01', 'Earlier', '', '09:00')
        rows = db.list_calendar_agenda(self.user, '2030-02-01')
        self.assertEqual([r['title'] for r in rows], ['Earlier', 'Updated'])
        self.assertEqual(rows[1]['completed'], 1)
        with self.assertRaises(ValueError):
            db.save_calendar_agenda(other, one, '2030-02-01', 'Hijack')
        db.delete_calendar_agenda(other, one)
        self.assertEqual(len(db.list_calendar_agenda(self.user, '2030-02-01')), 2)
        for invalid in ('2030-02-30', '2020-1-01', 'bad'):
            with self.assertRaises(ValueError):
                db.save_calendar_agenda(self.user, one, invalid, 'Task')
        with self.assertRaises(ValueError):
            db.save_calendar_agenda(self.user, one, '2030-02-01', ' ', local_time='25:00')
        db.delete_calendar_agenda(self.user, one)
        db.delete_calendar_agenda(self.user, one)
        self.assertEqual(len(db.list_calendar_agenda(self.user, '2030-02-01')), 1)

    def test_full_sqlite_backup_contains_local_agenda(self):
        import sqlite3, uuid
        item = str(uuid.uuid4())
        self.db.save_calendar_agenda(self.user, item, '2031-01-01', 'Backup check')
        backup = self.db.backup_database()
        self.assertTrue(backup)
        with sqlite3.connect(backup) as copy:
            row = copy.execute('SELECT title FROM calendar_agenda_items WHERE id=?', (item,)).fetchone()
        self.assertEqual(row[0], 'Backup check')



if __name__ == '__main__':
    unittest.main()
