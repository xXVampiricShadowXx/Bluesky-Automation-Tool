"""Project-wide identity settings shared by the dashboard, fetcher, and publisher."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from dotenv import dotenv_values, set_key

VERSION = "1.3.1"
REPO_URL = "https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool"
USER_AGENT = f"BlueskyAutomationTool/{VERSION} (+{REPO_URL})"
DEFAULT_BOT_NAME = "Bluesky Automation Tool"

# The former built-in feed is still available as an optional example. Only
# existing installations inherit the old account restriction (see db.init_db).
LEGACY_REPOST_DID = "did:plc:uwnijebztfbgkyeqkhp2ddmx"
AP_WORLD_FEED = f"at://{LEGACY_REPOST_DID}/app.bsky.feed.generator/ap-world-news"


def bot_name() -> str:
    """Display name for the dashboard; set BOT_NAME in .env to brand your copy."""
    return " ".join(os.getenv("BOT_NAME", "").split())[:40] or DEFAULT_BOT_NAME


def bot_initials(name: str | None = None) -> str:
    name = name or bot_name()
    if name == DEFAULT_BOT_NAME:
        return "BAT"
    words = [word for word in name.replace("-", " ").split() if word[:1].isalnum()]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    return name[:2].upper()


def save_first_account(path: Path, handle: str, password: str) -> None:
    """Replace the local dotenv file atomically, preserving unrelated settings.

    A second browser or a manual edit may have filled it in since startup.
    Never overwrite an existing password from the dashboard.
    """
    if path.is_symlink() or (path.exists() and dotenv_values(path).get("BLUESKY_APP_PASSWORD")):
        raise ValueError("Account settings already exist. Check your .env file and restart.")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".env.", delete=False) as temp:
        temporary_path = Path(temp.name)
    try:
        if path.exists():
            temporary_path.write_bytes(path.read_bytes())
        set_key(temporary_path, "BLUESKY_HANDLE", handle, quote_mode="never")
        set_key(temporary_path, "BLUESKY_APP_PASSWORD", password, quote_mode="never")
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
