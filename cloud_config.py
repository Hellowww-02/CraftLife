"""Optional cloud settings: external overrides and bundled public defaults."""
from __future__ import annotations

import os
import json
import sys
from dataclasses import dataclass
from pathlib import Path

# Source mode: .env beside cloud_config.py.
# PyInstaller mode: .env remains external beside CraftLife.exe, never inside _MEIPASS.
PROJECT_ROOT = (Path(sys.executable).resolve().parent
                if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parent)
ENV_PATH = PROJECT_ROOT / ".env"

try:
    from dotenv import load_dotenv
    # Always load the .env beside cloud_config.py, independent of terminal cwd.
    load_dotenv(dotenv_path=ENV_PATH, override=False)
except ImportError:
    pass


def _bundled_public_config() -> tuple[str, str]:
    # PyInstaller one-dir/one-file resources live under _MEIPASS, not beside .exe.
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    try:
        data = json.loads((base / "public_cloud.json").read_text(encoding="utf-8"))
        url, key = data.get("url", ""), data.get("publishable_key", "")
        if not isinstance(url, str) or not isinstance(key, str):
            return "", ""
        return url.strip().rstrip("/"), key.strip()
    except (OSError, ValueError, AttributeError):
        return "", ""


@dataclass(frozen=True)
class CloudConfig:
    url: str
    publishable_key: str
    enabled: bool = True
    sync_interval_seconds: int = 60
    profile_bucket: str = "profile-photos"
    gallery_bucket: str = "love-space-photos"
    chat_bucket: str = "chat-attachments"
    backup_bucket: str = "tracker-backups"

    @property
    def configured(self) -> bool:
        return bool(self.enabled and self.url and self.publishable_key)


def load_cloud_config() -> CloudConfig:
    enabled = os.getenv("CRAFTLIFE_CLOUD_ENABLED", "true").strip().lower() not in {
        "0", "false", "no", "off"
    }
    try:
        interval = max(15, int(os.getenv("CRAFTLIFE_SYNC_INTERVAL_SECONDS", "60")))
    except ValueError:
        interval = 60
    url = (os.getenv("SUPABASE_URL", "").strip()
           or os.getenv("NEXT_PUBLIC_SUPABASE_URL", "").strip()).rstrip("/")
    key = (os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
           or os.getenv("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "").strip()
           or os.getenv("SUPABASE_ANON_KEY", "").strip())
    # A partial override stays unconfigured: never mix credentials for projects.
    if not url and not key:
        url, key = _bundled_public_config()
    return CloudConfig(url=url, publishable_key=key, enabled=enabled,
                       sync_interval_seconds=interval)
