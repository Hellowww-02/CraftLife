"""Safety and offline configuration checks for the D11 example."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class EnvExampleTest(unittest.TestCase):
    def test_example_only_enables_empty_public_cloud_fields(self):
        text = (ROOT / '.env.example').read_text(encoding='utf-8')
        active = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
        self.assertEqual(active, ['SUPABASE_URL=', 'SUPABASE_PUBLISHABLE_KEY='])
        for key in ('CRAFTLIFE_JWT_SECRET', 'SUPABASE_JWT_SECRET', 'CRAFTLIFE_PG_PASSWORD', 'GEMINI_API_KEY'):
            self.assertFalse(any(line.startswith(key + '=') for line in active))

    def test_git_ignores_private_files_but_not_example(self):
        for name in ('.env', '.env.local'):
            self.assertEqual(subprocess.run(['git', 'check-ignore', '-q', name], cwd=ROOT).returncode, 0)
        self.assertEqual(subprocess.run(['git', 'check-ignore', '-q', '.env.example'], cwd=ROOT).returncode, 1)

    def test_dotenv_is_loaded_without_overriding_process_environment(self):
        try:
            import dotenv  # noqa: F401
        except ImportError:
            self.skipTest('python-dotenv is not installed')
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(ROOT / 'cloud_config.py', tmp)
            (Path(tmp) / '.env').write_text('SUPABASE_URL=https://example.invalid\nSUPABASE_PUBLISHABLE_KEY=example-public-only\n')
            env = {k: v for k, v in os.environ.items() if not k.startswith(('CRAFTLIFE_', 'SUPABASE_', 'NEXT_PUBLIC_SUPABASE_'))}
            env['SUPABASE_URL'] = 'https://override.invalid'
            command = "import cloud_config; c=cloud_config.load_cloud_config(); assert c.url == 'https://override.invalid'; assert c.publishable_key == 'example-public-only'"
            subprocess.run([sys.executable, '-c', command], cwd=tmp, env=env, check=True)

    def test_example_cloud_is_unconfigured_in_isolated_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(ROOT / 'cloud_config.py', tmp)
            shutil.copy(ROOT / '.env.example', Path(tmp) / '.env')
            env = {k: v for k, v in os.environ.items() if not k.startswith(('CRAFTLIFE_', 'SUPABASE_', 'NEXT_PUBLIC_SUPABASE_'))}
            command = 'import cloud_config; c=cloud_config.load_cloud_config(); assert not c.configured; assert c.sync_interval_seconds == 60'
            subprocess.run([sys.executable, '-c', command], cwd=tmp, env=env, check=True)

if __name__ == '__main__':
    unittest.main()
