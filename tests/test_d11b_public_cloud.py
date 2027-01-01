"""Public configuration fallback, precedence, safe packaging and offline behavior."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import cloud_config
from scripts.prepare_public_cloud import validate

class PublicCloudTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start(); self.addCleanup(self.env.stop)
        self.bundle = patch.object(cloud_config.sys, '_MEIPASS', str(self.base), create=True)
        self.bundle.start(); self.addCleanup(self.bundle.stop)

    def write_public(self, url='https://sample.supabase.co', key='sb_publishable_abcdefghijklmnop'):
        (self.base / 'public_cloud.json').write_text(json.dumps({'url': url, 'publishable_key': key}))

    def test_builtin_without_environment(self):
        self.write_public(); config = cloud_config.load_cloud_config()
        self.assertTrue(config.configured); self.assertEqual(config.url, 'https://sample.supabase.co')

    def test_complete_override_wins(self):
        self.write_public()
        with patch.dict(os.environ, {'SUPABASE_URL':'https://other.example', 'SUPABASE_ANON_KEY':'legacy-public'}):
            config = cloud_config.load_cloud_config()
        self.assertEqual((config.url, config.publishable_key), ('https://other.example', 'legacy-public'))

    def test_partial_override_does_not_mix_projects(self):
        self.write_public()
        with patch.dict(os.environ, {'SUPABASE_URL':'https://other.example'}):
            config = cloud_config.load_cloud_config()
        self.assertFalse(config.configured); self.assertEqual(config.publishable_key, '')

    def test_explicit_off_even_if_bundled(self):
        self.write_public()
        with patch.dict(os.environ, {'CRAFTLIFE_CLOUD_ENABLED':'0'}):
            self.assertFalse(cloud_config.load_cloud_config().configured)

    def test_missing_malformed_and_empty_fallback(self):
        self.assertFalse(cloud_config.load_cloud_config().configured)
        (self.base/'public_cloud.json').write_text('{oops')
        self.assertFalse(cloud_config.load_cloud_config().configured)
        self.write_public('', '')
        self.assertFalse(cloud_config.load_cloud_config().configured)

    def test_public_validation_rejects_secret_and_non_origin(self):
        self.assertEqual(validate('https://example.supabase.co/', 'sb_publishable_abcdefghijklmnop')[0], 'https://example.supabase.co')
        for url, key in [('https://example.supabase.co', 'sb_secret_abcdefghijklmnop'),
                         ('https://example.supabase.co', 'service_role'),
                         ('https://user:password@example.com', 'sb_publishable_abcdefghijklmnop'),
                         ('https://example.com/path', 'sb_publishable_abcdefghijklmnop'),
                         ('http://example.com', 'sb_publishable_abcdefghijklmnop')]:
            with self.subTest(url=url, key=key), self.assertRaises(ValueError): validate(url, key)

    def test_spec_bundles_only_public_config_file(self):
        source = (Path(__file__).resolve().parents[1] / 'CraftLife.spec').read_text()
        self.assertIn('datas.append((str(PUBLIC_CONFIG), "."))', source)
        self.assertIn('if os.environ.get("CRAFTLIFE_BUNDLE_PUBLIC_CLOUD") == "1":', source)
        self.assertIn('.release-public-cloud', source)

if __name__ == '__main__': unittest.main()
