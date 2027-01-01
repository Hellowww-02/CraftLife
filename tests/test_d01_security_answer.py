"""D01: exact security answers and safe legacy compatibility."""
import unittest

from tests.harness import TempDatabase


class SecurityAnswerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TempDatabase()
        cls.ctx.__enter__()
        cls.db = cls.ctx.db
        cls.db.init_db()
        cls.uid = cls.ctx.make_user("d01security")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_new_answer_compares_exact_case_character_and_whitespace(self):
        self.db.set_security_question(self.uid, "1", " AbC! ")
        self.assertFalse(self.db.security_answer_is_legacy(self.uid))
        self.assertTrue(self.db.verify_security_answer(self.uid, " AbC! "))
        for wrong in (" abc! ", " AbC? ", "AbC!"):
            self.assertFalse(self.db.verify_security_answer(self.uid, wrong))

    def test_old_answer_remains_available_until_replaced(self):
        conn = self.db.get_conn()
        conn.execute("UPDATE users SET security_answer_hash=? WHERE id=?",
                     (self.db._hash_password("legacy!"), self.uid))
        conn.commit()
        conn.close()
        self.assertTrue(self.db.security_answer_is_legacy(self.uid))
        self.assertTrue(self.db.verify_security_answer(self.uid, " LEGACY! "))
        self.db.set_security_question(self.uid, "1", "NeW!")
        self.assertFalse(self.db.security_answer_is_legacy(self.uid))
        self.assertTrue(self.db.verify_security_answer(self.uid, "NeW!"))
        self.assertFalse(self.db.verify_security_answer(self.uid, "new!"))
        self.assertFalse(self.db.verify_security_answer(self.uid, "legacy!"))

    def test_new_hash_is_salted_and_never_contains_answer(self):
        self.db.set_security_question(self.uid, "2", "CaseSensitive!")
        conn = self.ctx.raw()
        try:
            first = conn.execute("SELECT security_answer_hash FROM users WHERE id=?", (self.uid,)).fetchone()[0]
        finally:
            conn.close()
        self.db.set_security_question(self.uid, "2", "CaseSensitive!")
        conn = self.ctx.raw()
        try:
            second = conn.execute("SELECT security_answer_hash FROM users WHERE id=?", (self.uid,)).fetchone()[0]
        finally:
            conn.close()
        self.assertNotEqual(first, second)
        self.assertNotIn("CaseSensitive!", first)
        self.assertTrue(first.startswith("security_exact_v1$pbkdf2_sha256$"))

    def test_empty_answer_does_not_replace_existing(self):
        self.db.set_security_question(self.uid, "1", "Valid!")
        with self.assertRaises(ValueError):
            self.db.set_security_question(self.uid, "1", "  ")
        self.assertTrue(self.db.verify_security_answer(self.uid, "Valid!"))

class RecoveryApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.harness import LiveApiServer
        cls.server = LiveApiServer("d01api")
        cls.server.__enter__()
        cls.db = cls.server.db
        cls.uid = cls.server.uid
        cls.api = cls.server.api

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def setUp(self):
        import rules_guard
        self.api._recovery_limiter = rules_guard.RateLimiter(rpm=10, burst=10)

    def post(self, path, payload):
        import json
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.server.base + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            return resp.status, json.load(resp)

    def test_question_and_case_sensitive_reset(self):
        self.db.set_security_question(self.uid, "1", "Hello! ")
        status, question = self.post('/api/auth/security-question', {'username': 'D01API'})
        self.assertEqual(status, 200)
        self.assertEqual(question['questionKey'], 'security_q1')
        self.assertNotIn('security_answer_hash', question)
        status, _ = self.post('/api/auth/reset', {'username': 'd01api', 'password': 'Newpass123', 'method': 'security', 'answer': 'hello! '})
        self.assertEqual(status, 400)
        status, body = self.post('/api/auth/reset', {'username': 'd01api', 'password': 'Newpass123', 'method': 'security', 'answer': 'Hello! '})
        self.assertEqual(status, 200)
        self.assertTrue(body['ok'])

    def test_legacy_recovery_requires_replacement(self):
        conn = self.db.get_conn()
        conn.execute('UPDATE users SET security_question=?,security_answer_hash=? WHERE id=?',
                     ('Apa makanan favorit Anda?', self.db._hash_password('old!'), self.uid))
        conn.commit(); conn.close()
        status, question = self.post('/api/auth/security-question', {'username': 'd01api'})
        self.assertEqual((status, question['questionKey'], question['legacy']), (200, 'security_q5', True))
        payload = {'username': 'd01api', 'password': 'Newpass123', 'method': 'security', 'answer': 'OLD!'}
        status, result = self.post('/api/auth/reset', payload)
        self.assertEqual((status, result['error']), (400, 'security_answer_upgrade_required'))
        self.assertTrue(self.db.security_answer_is_legacy(self.uid))
        status, result = self.post('/api/auth/reset', {**payload, 'newAnswer': 'NewCase!'})
        self.assertEqual(status, 200)
        self.assertTrue(result['ok'])
        self.assertFalse(self.db.security_answer_is_legacy(self.uid))
        self.assertFalse(self.db.verify_security_answer(self.uid, 'newcase!'))
        self.assertTrue(self.db.verify_security_answer(self.uid, 'NewCase!'))

    def test_invalid_password_does_not_consume_backup_code(self):
        code = self.db.generate_backup_codes(self.uid, 1)[0]
        payload = {'username': 'd01api', 'method': 'backup', 'code': code}
        self.assertEqual(self.post('/api/auth/reset', {**payload, 'password': 'short'})[0], 400)
        self.assertEqual(self.post('/api/auth/reset', {**payload, 'password': 'Newpass123'})[0], 200)
        self.assertEqual(self.post('/api/auth/reset', {**payload, 'password': 'Newpass456'})[0], 400)

    def test_recovery_rate_limit(self):
        for _ in range(10):
            self.assertNotEqual(self.post('/api/auth/security-question', {'username': 'unknown'})[0], 429)
        self.assertEqual(self.post('/api/auth/security-question', {'username': 'unknown'})[0], 429)


if __name__ == "__main__":
    unittest.main()
