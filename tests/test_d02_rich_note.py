"""Isolated rich-note transfer tests: integrity, sanitization, ownership."""
import base64
import os
import unittest
from tests.harness import TempDatabase


class RichNoteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase(); cls.ctx.__enter__()
        cls.db = cls.ctx.db; cls.db.init_db()
        cls.uid = cls.ctx.make_user('d02owner')
        cls.other = cls.ctx.make_user('d02other')
        cls.nid = cls.db.create_learning_notebook(cls.uid, 'Notebook')['notebook_id']
        conn = cls.ctx.raw()
        conn.execute("INSERT INTO notes(user_id,title,content) VALUES(?,?,?)", (cls.uid, 'Note', '<p>Original</p>'))
        cls.note = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.commit(); conn.close()
        import studio_api
        studio_api.db = cls.db
        cls.studio = studio_api

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def transfer(self, html, user=None, note=None, notebook=None):
        nid = notebook or self.nid
        return self.studio.handle_post(f'/api/learning/notebooks/{nid}/sources', user or self.uid,
            {'noteId': note or self.note, 'title':'source', 'content':'Plain AI text', 'richHtml':html},
            ['api', 'learning', 'notebooks', str(nid), 'sources'])['result']

    def test_format_and_plain_content_survive(self):
        result = self.transfer('<h1 style="color:red">Heading</h1><p>Text <b>bold</b> <font size="6" color="#aabbcc">large</font></p><ul><li>One</li></ul><table><tr><td>cell</td></tr></table>')
        self.assertTrue(result['ok'])
        src = self.db.get_learning_source(result['source_id'], self.uid)
        self.assertEqual(src['content'], 'Plain AI text')
        self.assertIn('<h1 style="color:red;">Heading</h1>', src['rich_html'])
        self.assertIn('<b>bold</b>', src['rich_html'])
        self.assertIn('<font color="#aabbcc" size="6">large</font>', src['rich_html'])
        self.assertIn('<table>', src['rich_html'])
        self.db.init_db(); self.db.init_db()
        self.assertEqual(self.db.get_learning_source(result['source_id'], self.uid)['rich_html'], src['rich_html'])

    def test_script_and_dangerous_attributes_removed(self):
        result = self.transfer('<p onclick="alert(1)">Safe<script>alert(1)</script><a href="javascript:alert(1)">link</a><iframe src="https://example.com"></iframe></p>')
        html = self.db.get_learning_source(result['source_id'], self.uid)['rich_html']
        for value in ('onclick', '<script', 'javascript:', '<iframe', 'alert(1)'):
            self.assertNotIn(value, html)
        self.assertIn('Safe', html)
        safe = self.transfer('<a href="https://example.com">source</a>')
        html = self.db.get_learning_source(safe['source_id'], self.uid)['rich_html']
        self.assertIn('href="https://example.com"', html)
        self.assertIn('target="_blank"', html)
        self.assertIn('noopener noreferrer', html)

    def test_owned_image_is_independent_snapshot(self):
        root = os.path.join(os.path.dirname(self.db.DB_PATH), 'craftlife_attachments', str(self.uid))
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, 'image.png')
        raw = b'\x89PNG\r\n\x1a\nexample'
        with open(path, 'wb') as f: f.write(raw)
        att = self.db.add_note_attachment(self.uid, self.note, 'image.png', 'image/png', len(raw), 'image', path)['attachment']['id']
        result = self.transfer(f'<img src="/api/notes/attachment/file?id={att}" alt="sample">')
        self.assertTrue(result['ok'])
        os.remove(path)
        html = self.db.get_learning_source(result['source_id'], self.uid)['rich_html']
        self.assertIn(base64.b64encode(raw).decode(), html)
        self.assertNotIn('/api/notes/attachment', html)
        self.db.delete_note_attachment(self.uid, att)

    def test_untrusted_and_cross_user_images_rejected(self):
        self.assertFalse(self.transfer('<img src="https://example.com/image.png">')['ok'])
        self.assertFalse(self.transfer('<img src="/api/notes/attachment/file?id=999999">')['ok'])
        self.assertFalse(self.transfer('<p>private</p>', user=self.other)['ok'])

    def test_non_image_attachment_survives_note_deletion_and_source_lookup(self):
        import json
        root = os.path.join(os.path.dirname(self.db.DB_PATH), 'craftlife_attachments', str(self.uid))
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, 'document.txt')
        raw = b'Learning attachment contents'
        with open(path, 'wb') as f: f.write(raw)
        note = self.db.add_note(self.uid, None, 'With file')['note_id']
        att = self.db.add_note_attachment(self.uid, note, 'document.txt', 'text/plain', len(raw), 'file', path)['attachment']['id']
        result = self.transfer(f'<p>Content</p><a href="/api/notes/attachment/file?id={att}">document.txt</a>', note=note)
        self.assertTrue(result['ok'])
        self.db.delete_note(note, self.uid)
        os.remove(path)
        src = self.db.get_learning_source(result['source_id'], self.uid)
        self.assertEqual(base64.b64decode(json.loads(src['rich_attachments'])[0]['data']), raw)
        self.assertNotIn('/api/notes/attachment', src['rich_html'])
        listed = self.db.get_learning_sources(self.nid, self.uid)
        self.assertTrue(all('rich_attachments' not in x and 'rich_html' not in x for x in listed))
        self.assertIsNone(self.db.get_learning_source(result['source_id'], self.other))
        parts = ['api', 'learning', 'source-content']
        response = self.studio.handle_post('/api/learning/source-content', self.uid, {'notebookId': self.nid, 'sourceId':result['source_id']}, parts)['result']
        self.assertEqual(response['source']['rich_attachments'], src['rich_attachments'])
        denied = self.studio.handle_post('/api/learning/source-content', self.other, {'notebookId': self.nid, 'sourceId':result['source_id']}, parts)['result']
        self.assertFalse(denied['ok'])

    def test_missing_attachment_fails_without_creating_source(self):
        note = self.db.add_note(self.uid, None, 'Missing file')['note_id']
        self.db.add_note_attachment(self.uid, note, 'missing.txt', 'text/plain', 3, 'file', '/missing/file')
        before = len(self.db.get_learning_sources(self.nid, self.uid))
        result = self.transfer('<p>content</p>', note=note)
        self.assertEqual(result['msg'], 'rich_note_attachment_unavailable')
        self.assertEqual(before, len(self.db.get_learning_sources(self.nid, self.uid)))

    def test_size_limit_and_inline_data_image(self):
        result = self.transfer('<p>' + ('x' * 1_000_001) + '</p>')
        self.assertEqual(result['msg'], 'rich_note_too_large')
        img = base64.b64encode(b'local image bytes').decode()
        result = self.transfer('<p><img src="data:image/png;base64,' + img + '"></p>')
        self.assertTrue(result['ok'])
        self.assertIn(img, self.db.get_learning_source(result['source_id'], self.uid)['rich_html'])
        self.assertFalse(self.transfer('<img src="data:image/svg+xml;base64,PHN2Zy8+">')['ok'])

    def test_legacy_plain_source_unchanged(self):
        result = self.db.add_learning_source(self.nid, self.uid, 'text', 'old', '', 'Old text')
        src = self.db.get_learning_source(result['source_id'], self.uid)
        self.assertEqual(src['content'], 'Old text')
        self.assertEqual(src['rich_html'], '')


if __name__ == '__main__': unittest.main()
