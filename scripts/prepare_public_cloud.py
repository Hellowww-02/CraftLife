"""Generate public-only build configuration; never read .env or other secrets."""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / '.release-public-cloud' / 'public_cloud.json'


def validate(url: str, key: str) -> tuple[str, str]:
    url, key = url.strip().rstrip('/'), key.strip()
    parts = urlsplit(url)
    if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
            or parts.port is not None or parts.path or parts.query or parts.fragment
            or not re.fullmatch(r'[a-zA-Z0-9.-]+', parts.hostname)):
        raise ValueError('URL must be an HTTPS origin without credentials, port, path, query or fragment')
    if not re.fullmatch(r'sb_publishable_[A-Za-z0-9_-]{12,}', key):
        raise ValueError('Key must be a modern sb_publishable_ key; never provide service or secret keys')
    return url, key


def main() -> None:
    parser = argparse.ArgumentParser(description='Prepare PUBLIC values only for a desktop release.')
    parser.add_argument('--url', required=True, help='Public HTTPS Supabase project origin')
    parser.add_argument('--publishable-key', required=True, help='Public sb_publishable_ key; not a secret')
    args = parser.parse_args()
    try:
        url, key = validate(args.url, args.publishable_key)
    except ValueError as exc:
        parser.error(str(exc))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps({'url': url, 'publishable_key': key}, indent=2) + '\n', encoding='utf-8')
    print('Public build configuration prepared:', OUTPUT)

if __name__ == '__main__':
    main()
