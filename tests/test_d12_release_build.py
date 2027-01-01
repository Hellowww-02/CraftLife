"""Release build must preserve exported translations and public-cloud opt-in."""
from pathlib import Path
import json
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ReleaseBuildTest(unittest.TestCase):
    def test_build_uses_current_i18n_export_not_legacy_catalog(self):
        script = (ROOT / 'scripts/build.ps1').read_text()
        self.assertIn('python scripts\\export_i18n.py', script)
        self.assertNotIn('Copy-Item ".\\web\\src\\i18n\\messages.json"', script)
        self.assertIn('throw "web build failed"', script)
        self.assertIn('PyInstaller failed with exit code', script)

    def test_public_cloud_is_opted_in_only_when_prepared(self):
        script = (ROOT / 'scripts/build.ps1').read_text()
        self.assertIn('if ($includePublicCloud)', script)
        self.assertIn('CRAFTLIFE_BUNDLE_PUBLIC_CLOUD = "1"', script)
        self.assertIn('_internal\\public_cloud.json', script)

    def test_version_anchors_and_lock(self):
        version = re.search(r'^APP_VERSION = "([^"]+)"', (ROOT / 'updater.py').read_text(), re.M).group(1)
        self.assertEqual(version, '2.0.1')
        lock = json.loads((ROOT / 'package-lock.json').read_text())
        for path, lockname in [('web/package.json', 'web'), ('packages/craftlife-core/package.json','packages/craftlife-core')]:
            self.assertEqual(json.loads((ROOT / path).read_text())['version'], version)
            self.assertEqual(lock['packages'][lockname]['version'], version)

if __name__ == '__main__': unittest.main()
