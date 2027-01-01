"""Offscreen smoke test for the native Notes-to-Learning path."""
import os
import unittest
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QTWEBENGINE_DISABLE_SANDBOX', '1')
try:
    from PyQt6.QtWidgets import QApplication, QDialog, QLineEdit, QListWidgetItem, QTextEdit, QWidget
    from PyQt6.QtCore import Qt
    import MainPyQt6 as ui
except ImportError:
    ui = None

@unittest.skipIf(ui is None, 'PyQt6 desktop dependencies are not installed')
class QtTransferTest(unittest.TestCase):
    def test_current_editor_rich_content_and_native_preview(self):
        from tests.harness import TempDatabase
        app = QApplication.instance() or QApplication([])
        with TempDatabase() as tmp:
            db = tmp.db; db.init_db(); uid = tmp.make_user('d02qt')
            nb = db.create_learning_notebook(uid, 'Qt test')['notebook_id']
            note = db.add_note(uid, None, 'Saved old')['note_id']
            widget = QWidget()
            widget.user_id = uid; widget.current_note_id = note
            widget.title_edit = QLineEdit('Unsaved title')
            widget.content_edit = QTextEdit()
            widget.content_edit.setHtml('<h1>Qt heading</h1><p><b>Rich bold</b></p>')
            widget._current_zoom = 100
            widget._unscale_html = lambda html, zoom: html
            widget.current_notebook_id = nb
            widget._format_char_count = str
            messages = []
            with patch.object(ui, 'db', db), patch.object(ui, '_show', side_effect=lambda *a: messages.append(a)), patch.object(ui.SND, 'complete'), patch.object(QDialog, 'exec', return_value=QDialog.DialogCode.Accepted):
                ui.NotesPage._send_to_learning(widget)
            sources = db.get_learning_sources(nb, uid)
            self.assertEqual(len(sources), 1, messages)
            src = db.get_learning_source(sources[0]['id'], uid)
            self.assertEqual(src['title'], 'Unsaved title')
            self.assertIn('Qt heading', src['content'])
            self.assertIn('font-weight', src['rich_html'])
            item = QListWidgetItem(); item.setData(Qt.ItemDataRole.UserRole, src['id'])
            def check_preview(dialog):
                edits = dialog.findChildren(QTextEdit)
                self.assertTrue(edits)
                self.assertIn('Qt heading', edits[0].toPlainText())
                self.assertIn('font-weight', edits[0].toHtml())
                return QDialog.DialogCode.Accepted
            with patch.object(ui, 'db', db), patch.object(ui, '_show', side_effect=lambda *a: messages.append(a)), patch.object(QDialog, 'exec', new=check_preview):
                ui.LearningPage._view_source(widget, item)
            self.assertFalse(any(a[-1] == 'error' for a in messages), messages)
            widget.close()

if __name__ == '__main__': unittest.main()
