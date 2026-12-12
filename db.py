"""SQLite persistence for feeds, original posts, user settings and activity."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO, Iterator

import config
import similarity
from automation import DEFAULT_TEMPLATE, NEWS_TEMPLATE, FeedOptions, Filters, RepostOptions
from feeds import canonical_story_key


BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = Path(os.getenv("BOT_DATA_DIR", str(BASE_DIR / "instance"))).resolve()
LOGO_DIR = INSTANCE_DIR / "logos"
DB_PATH = INSTANCE_DIR / "bot.sqlite3"
STORY_KEY_VERSION = "4"

# One SQLite connection shared by the whole app (the background worker and every
# web request), instead of opening and closing a new connection on every db.* call.
# The lock makes threads take turns, so their reads and writes never interleave.
_conn: sqlite3.Connection | None = None
_conn_lock = threading.RLock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def acquire_worker_lock() -> BinaryIO:
    """An OS lock protects this data folder even if process lookup is unavailable.

    Hold the returned file open for the worker's lifetime. The OS releases it
    on exit, including an unclean shutdown while a post was being delivered.
    """
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    lock = (INSTANCE_DIR / "bot.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise
    return lock


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    global _conn
    with _conn_lock:
        if _conn is None:
            _conn = _connect()
        try:
            yield _conn
            _conn.commit()
        except Exception:
            _conn.rollback()
            raise


def backup_database(keep: int = 7) -> Path:
    """Write a consistent online snapshot to instance/backups and prune old ones."""
    global _conn
    backup_dir = INSTANCE_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"bot-{datetime.now():%Y%m%d-%H%M%S}.sqlite3"
    destination = sqlite3.connect(target)
    try:
        with _conn_lock:
            if _conn is None:
                _conn = _connect()
            _conn.backup(destination)
    finally:
        destination.close()
    for old in sorted(backup_dir.glob("bot-*.sqlite3"))[:-keep]:
        old.unlink(missing_ok=True)
    return target


def init_db() -> None:
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    with connection() as conn:
        # Check before creating any tables. A database with the old settings
        # table used the news defaults even if the user had no feeds yet.
        upgrading = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'settings'"
        ).fetchone() is not None
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                logo_filename TEXT NOT NULL,
                logo_alt TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS feeds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
                url TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 0,
                etag TEXT,
                last_modified TEXT,
                last_checked TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
                item_key TEXT NOT NULL,
                headline TEXT NOT NULL,
                article_url TEXT NOT NULL,
                published_at TEXT,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at TEXT,
                bsky_uri TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(feed_id, item_key)
            );

            CREATE TABLE IF NOT EXISTS seen_stories (
                story_key TEXT PRIMARY KEY,
                first_seen_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS repost_attempts (
                post_uri TEXT PRIMARY KEY,
                post_cid TEXT NOT NULL,
                status TEXT NOT NULL,
                repost_uri TEXT,
                last_error TEXT,
                attempted_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS originals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_key TEXT,
                text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                account_did TEXT,
                language TEXT NOT NULL DEFAULT '',
                scheduled_at TEXT,
                next_attempt_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                bsky_uri TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_originals_due ON originals(status, next_attempt_at);
            CREATE INDEX IF NOT EXISTS idx_feeds_enabled ON feeds(enabled);
            CREATE INDEX IF NOT EXISTS idx_items_status_due ON items(status, next_attempt_at);
            CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at DESC);
            """
        )

        if "submission_key" not in {row["name"] for row in conn.execute("PRAGMA table_info(originals)")}:
            conn.execute("ALTER TABLE originals ADD COLUMN submission_key TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_originals_submission ON originals(submission_key)")
        item_columns = {row["name"] for row in conn.execute("PRAGMA table_info(items)")}
        if "credit" not in item_columns:
            # Wire agency (e.g. "Associated Press") named in the feed's byline.
            conn.execute("ALTER TABLE items ADD COLUMN credit TEXT")
        if "post_options" not in item_columns:
            conn.execute("ALTER TABLE items ADD COLUMN post_options TEXT")
        feed_columns = {row["name"] for row in conn.execute("PRAGMA table_info(feeds)")}
        for column in ("options", "preview"):
            if column not in feed_columns:
                conn.execute(f"ALTER TABLE feeds ADD COLUMN {column} TEXT")

        # Story-key versions key some sites by article id (v2: DW, ABC; v3: RTÉ).
        # Register every known story under its current key too, so nothing already
        # seen looks new and gets re-posted.
        key_version = conn.execute(
            "SELECT value FROM settings WHERE key = 'story_key_version'"
        ).fetchone()
        if not key_version or key_version["value"] != STORY_KEY_VERSION:
            story_history: dict[str, str] = {}
            old_stories = conn.execute(
                "SELECT story_key, first_seen_at FROM seen_stories"
            ).fetchall()
            for story in old_stories:
                story_key = canonical_story_key(story["story_key"])
                if story_key:
                    first_seen_at = story["first_seen_at"]
                    previous = story_history.get(story_key)
                    if previous is None or first_seen_at < previous:
                        story_history[story_key] = first_seen_at
            for item in conn.execute("SELECT article_url, created_at FROM items").fetchall():
                story_key = canonical_story_key(item["article_url"])
                if story_key:
                    previous = story_history.get(story_key)
                    if previous is None or item["created_at"] < previous:
                        story_history[story_key] = item["created_at"]
            conn.execute("DELETE FROM seen_stories")
            conn.executemany(
                "INSERT INTO seen_stories(story_key, first_seen_at) VALUES(?, ?)",
                story_history.items(),
            )
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES('story_key_version', ?)",
                (STORY_KEY_VERSION,),
            )

        # One-time backfill: rebuild seen_stories/duplicate status from whatever
        # is already in items. Only needs to run once ever, so it's gated behind
        # a settings flag instead of re-scanning the whole items table on every
        # single startup.
        already_migrated = conn.execute(
            "SELECT value FROM settings WHERE key = 'dedup_migrated'"
        ).fetchone()
        if not already_migrated:
            existing_items = conn.execute(
                "SELECT id, article_url, status, created_at FROM items ORDER BY id"
            ).fetchall()
            grouped: dict[str, list[sqlite3.Row]] = {}
            for item in existing_items:
                story_key = canonical_story_key(item["article_url"])
                if not story_key:
                    continue
                grouped.setdefault(story_key, []).append(item)
                conn.execute(
                    "INSERT OR IGNORE INTO seen_stories(story_key, first_seen_at) VALUES(?, ?)",
                    (story_key, item["created_at"]),
                )
            for rows in grouped.values():
                pending_rows = [row for row in rows if row["status"] == "pending"]
                has_seen_nonpending_copy = any(row["status"] != "pending" for row in rows)
                duplicates = pending_rows if has_seen_nonpending_copy else pending_rows[1:]
                for duplicate in duplicates:
                    conn.execute(
                        "UPDATE items SET status = 'duplicate' WHERE id = ?",
                        (duplicate["id"],),
                    )
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES('dedup_migrated', '1')"
            )

        defaults = {
            "autopost_enabled": "0",
            "reposting_enabled": "0",
            "geopolitics_only": "1" if upgrading else "0",
            "match_titles": "1" if upgrading else "0",
            "default_template": NEWS_TEMPLATE if upgrading else DEFAULT_TEMPLATE,
            "post_language": "en" if upgrading else "",
            "repost_feed_uri": config.AP_WORLD_FEED if upgrading else "",
            "repost_limit": "0" if upgrading else "5",
            "repost_account_did": (
                config.LEGACY_REPOST_DID
                if upgrading and "BLUESKY_REPOST_ACCOUNT_DID" not in os.environ else ""
            ),
        }
        conn.executemany(
            "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", defaults.items()
        )
        # A crash can interrupt a scheduled send. Recovery uses the same
        # Bluesky record key even when the original response was lost.
        conn.execute("UPDATE originals SET status = 'scheduled' WHERE status = 'sending'")


def setting(key: str, default: str = "") -> str:
    with connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    set_settings({key: value})


def set_settings(values: dict[str, str]) -> None:
    with connection() as conn:
        conn.executemany(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            values.items(),
        )


def repost_options() -> RepostOptions:
    with connection() as conn:
        values = dict(conn.execute("SELECT key, value FROM settings WHERE key LIKE 'repost_%'"))
    return RepostOptions(
        uri=os.getenv("BLUESKY_REPOST_FEED_URI", "").strip() or values.get("repost_feed_uri", ""),
        account_did=(os.getenv("BLUESKY_REPOST_ACCOUNT_DID", "").strip()
                     or values.get("repost_account_did", "") or values.get("repost_pin", "")),
        filters=Filters(
            topic=values.get("repost_topic", "default"),
            include=values.get("repost_include", ""),
            exclude=values.get("repost_exclude", ""),
        ),
        limit=int(values.get("repost_limit", "5")),
    )


def pause_autopost() -> None:
    with connection() as conn:
        conn.execute("UPDATE settings SET value = '0' WHERE key = 'autopost_enabled'")
        conn.execute("UPDATE items SET status = 'paused' WHERE status = 'pending'")


def add_event(level: str, message: str) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO events(level, message, created_at) VALUES(?, ?, ?)",
            (level, message[:500], utc_now()),
        )


def list_events(limit: int = 12) -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()


def add_source(name: str, logo_filename: str = "", logo_alt: str = "") -> int:
    with connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sources(name, logo_filename, logo_alt, created_at) "
            "VALUES(?, ?, ?, ?)",
            (name, logo_filename, logo_alt, utc_now()),
        )
        return int(cursor.lastrowid)


def list_sources() -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            """SELECT s.*, COUNT(f.id) AS feed_count
               FROM sources s LEFT JOIN feeds f ON f.source_id = s.id
               GROUP BY s.id ORDER BY lower(s.name)"""
        ).fetchall()


def get_source(source_id: int) -> sqlite3.Row | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()


def update_source(source_id: int, name: str, filename: str | None, alt: str) -> str | None:
    """Keep feed subscriptions and delivery history when a profile changes.

    None retains the logo. An empty string removes it. Return any old, unused
    file for cleanup after the update commits.
    """
    with connection() as conn:
        source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        if not source:
            raise ValueError("This source no longer exists.")
        previous = source["logo_filename"]
        if filename is None:
            filename = previous
        if name != source["name"]:
            # Even queued stories from earlier versions retain their credit.
            pending = conn.execute(
                """SELECT i.id, i.post_options FROM items i JOIN feeds f ON f.id = i.feed_id
                   WHERE f.source_id = ? AND i.status = 'pending'""", (source_id,),
            ).fetchall()
            for item in pending:
                options = json.loads(item["post_options"] or "{}")
                options.setdefault("source_name", source["name"])
                conn.execute("UPDATE items SET post_options = ? WHERE id = ?",
                             (json.dumps(options, ensure_ascii=False), item["id"]))
        conn.execute(
            "UPDATE sources SET name = ?, logo_filename = ?, logo_alt = ? WHERE id = ?",
            (name, filename, alt if filename else "", source_id),
        )
        if previous and previous != filename and not conn.execute(
            "SELECT 1 FROM sources WHERE logo_filename = ?", (previous,)
        ).fetchone():
            return previous
    return None


def delete_source(source_id: int) -> str | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT logo_filename FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        if row:
            conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            return row["logo_filename"]
    return None


def _preview(items: list[dict]) -> str | None:
    if not items:
        return None
    latest = max(items, key=lambda entry: entry.get("published_at") or "")
    fields = ("headline", "url", "summary", "credit", "geopolitical", "sport", "topic_reason")
    return json.dumps({key: latest.get(key) for key in fields}, ensure_ascii=False)


def add_feed(
    source_id: int | None, url: str, *, new_source: str = "",
    options: FeedOptions | None = None, sample: list[dict] | None = None,
    etag: str | None = None, last_modified: str | None = None,
) -> int:
    """A quick-add profile and its paused feed are saved in one transaction."""
    if options is None:
        options = FeedOptions(template=setting("default_template", DEFAULT_TEMPLATE))
    with connection() as conn:
        if source_id is None:
            if not new_source:
                raise ValueError("Enter a source name.")
            source_id = conn.execute(
                "INSERT INTO sources(name, logo_filename, logo_alt, created_at) VALUES(?, '', '', ?)",
                (new_source, utc_now()),
            ).lastrowid
        cursor = conn.execute(
            """INSERT INTO feeds(source_id, url, enabled, options, preview, etag, last_modified, created_at)
               VALUES(?, ?, 0, ?, ?, ?, ?, ?)""",
            (source_id, url, options.encode(), _preview(sample or []), etag, last_modified, utc_now()),
        )
        return int(cursor.lastrowid)


def update_feed_options(feed_id: int, options: FeedOptions) -> None:
    with connection() as conn:
        changed = conn.execute("UPDATE feeds SET options = ? WHERE id = ?", (options.encode(), feed_id))
        if not changed.rowcount:
            raise ValueError("Feed not found.")


def feed_preview(feed: sqlite3.Row) -> dict | None:
    if feed["preview"]:
        return json.loads(feed["preview"])
    # Upgraded feeds already have history. Don't make a network request to
    # populate the editor, or add an item to the deduplication history.
    with connection() as conn:
        row = conn.execute(
            """SELECT headline, article_url AS url, credit FROM items
               WHERE feed_id = ? ORDER BY id DESC LIMIT 1""", (feed["id"],)
        ).fetchone()
        return dict(row) if row else None


def list_feeds() -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            """SELECT f.*, s.name AS source_name,
                      (SELECT headline FROM items i WHERE i.feed_id = f.id
                       ORDER BY i.id DESC LIMIT 1) AS latest_headline
               FROM feeds f JOIN sources s ON s.id = f.source_id
               ORDER BY f.id DESC"""
        ).fetchall()


def get_feed(feed_id: int) -> sqlite3.Row | None:
    with connection() as conn:
        return conn.execute(
            """SELECT f.*, s.name AS source_name, s.logo_filename, s.logo_alt
               FROM feeds f JOIN sources s ON s.id = f.source_id WHERE f.id = ?""",
            (feed_id,),
        ).fetchone()


def enabled_feeds() -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            """SELECT f.*, s.name AS source_name, s.logo_filename, s.logo_alt
               FROM feeds f JOIN sources s ON s.id = f.source_id
               WHERE f.enabled = 1 ORDER BY f.id"""
        ).fetchall()


def update_feed_fetch(
    feed_id: int,
    *,
    etag: str | None,
    last_modified: str | None,
    error: str | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            """UPDATE feeds SET etag = ?, last_modified = ?, last_checked = ?, last_error = ?
               WHERE id = ?""",
            (etag, last_modified, utc_now(), error[:500] if error else None, feed_id),
        )


def enable_feed_and_seed(
    feed_id: int,
    *,
    etag: str | None,
    last_modified: str | None,
    items: list[dict],
) -> int:
    """Enable a feed and mark its current contents as baseline, never backfill them."""
    with connection() as conn:
        for item in items:
            seen = conn.execute(
                "INSERT OR IGNORE INTO seen_stories(story_key, first_seen_at) VALUES(?, ?)",
                (item["key"], utc_now()),
            )
            if seen.rowcount != 1:
                continue
            conn.execute(
                """INSERT OR IGNORE INTO items
                   (feed_id, item_key, headline, article_url, published_at, credit, status, created_at)
                   VALUES(?, ?, ?, ?, ?, ?, 'baseline', ?)""",
                (
                    feed_id,
                    item["key"],
                    item["headline"],
                    item["url"],
                    item.get("published_at"),
                    item.get("credit"),
                    utc_now(),
                ),
            )
        conn.execute(
            "UPDATE items SET status = 'baseline' WHERE feed_id = ? AND status IN ('pending', 'paused')",
            (feed_id,),
        )
        conn.execute(
            """UPDATE feeds SET enabled = 1, etag = ?, last_modified = ?, preview = COALESCE(?, preview),
               last_checked = ?, last_error = NULL WHERE id = ?""",
            (etag, last_modified, _preview(items), utc_now(), feed_id),
        )
    return len(items)


def disable_feed(feed_id: int) -> None:
    with connection() as conn:
        conn.execute("UPDATE feeds SET enabled = 0 WHERE id = ?", (feed_id,))
        conn.execute(
            "UPDATE items SET status = 'paused' WHERE feed_id = ? AND status = 'pending'",
            (feed_id,),
        )


def delete_feed(feed_id: int) -> None:
    with connection() as conn:
        conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))


def store_feed_items(
    feed_id: int,
    items: list[dict],
    status: str,
    *,
    etag: str | None,
    last_modified: str | None,
) -> list[tuple[int, str]]:
    """Store a fetched feed and its metadata atomically; return new (id, status) pairs."""
    with connection() as conn:
        feed = conn.execute(
            """SELECT f.enabled, f.options, s.name FROM feeds f JOIN sources s ON s.id = f.source_id
               WHERE f.id = ?""",
            (feed_id,),
        ).fetchone()
        if not feed or not feed["enabled"]:
            return []
        settings = dict(conn.execute(
            """SELECT key, value FROM settings
               WHERE key IN ('autopost_enabled', 'geopolitics_only', 'match_titles', 'post_language')"""
        ))
        if status == "pending" and settings.get("autopost_enabled") != "1":
            status = "paused"
        options = FeedOptions.decode(feed["options"])
        topic_filter = settings.get("geopolitics_only") == "1"
        compare_titles = (
            settings.get("match_titles") == "1" if options.similar == "default" else options.similar == "on"
        )
        now = utc_now()
        recent_headlines: list[tuple[frozenset[str], str, str]] | None = None
        inserted: list[tuple[int, str]] = []
        for item in items:
            seen = conn.execute(
                "INSERT OR IGNORE INTO seen_stories(story_key, first_seen_at) VALUES(?, ?)",
                (item["key"], now),
            )
            if seen.rowcount != 1:
                continue
            item_status, reason = status, None
            if status != "baseline":
                reason = options.filters.reason(item["headline"], topic_filter, item=item)
                if reason:
                    item_status = "filtered"
            if compare_titles and item_status in {"pending", "paused"}:
                tokens = similarity.headline_tokens(item["headline"])
                if recent_headlines is None:
                    recent_headlines = _recent_headlines(conn)
                match = next((r for r in recent_headlines if similarity.same_story(tokens, r[0])), None)
                if match:
                    item_status = "duplicate"
                    reason = f"Same story already covered ({match[2]}): {match[1]}"[:500]
                else:
                    recent_headlines.append((tokens, item["headline"], feed["name"]))
            # Freeze formatting at queue time. Edits should never rewrite a
            # retry or change the content of a post already in flight.
            post_options = None
            if item_status == "pending":
                post_options = json.dumps({
                    "template": options.template,
                    "card": options.card,
                    "language": settings.get("post_language", ""),
                    "summary": item.get("summary", "") if "{summary}" in options.template else "",
                }, ensure_ascii=False)
            cursor = conn.execute(
                """INSERT OR IGNORE INTO items
                   (feed_id, item_key, headline, article_url, published_at, credit, status,
                    last_error, created_at, post_options)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    feed_id,
                    item["key"],
                    item["headline"],
                    item["url"],
                    item.get("published_at"),
                    item.get("credit"),
                    item_status,
                    reason,
                    now,
                    post_options,
                ),
            )
            if cursor.rowcount == 1:
                inserted.append((int(cursor.lastrowid), item_status))
        conn.execute(
            """UPDATE feeds SET etag = ?, last_modified = ?, last_checked = ?, last_error = NULL,
               preview = COALESCE(?, preview)
               WHERE id = ?""",
            (etag, last_modified, now, _preview(items), feed_id),
        )
        return inserted


def _recent_headlines(conn: sqlite3.Connection) -> list[tuple[frozenset[str], str, str]]:
    """Headlines posted or queued recently, for same-story detection."""
    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=similarity.WINDOW_HOURS)
    ).isoformat(timespec="seconds")
    rows = conn.execute(
        """SELECT i.headline, s.name FROM items i JOIN feeds f ON f.id = i.feed_id
           JOIN sources s ON s.id = f.source_id
           WHERE i.status IN ('posted', 'pending', 'paused') AND i.created_at >= ?""",
        (cutoff,),
    ).fetchall()
    return [(similarity.headline_tokens(r["headline"]), r["headline"], r["name"]) for r in rows]


def stagger_pending(item_ids: list[int], gap_seconds: float) -> None:
    """Space newly queued stories oldest-first, regardless of feed completion order."""
    if len(item_ids) < 2:
        return
    with connection() as conn:
        placeholders = ",".join("?" for _ in item_ids)
        ordered_ids = [
            row["id"] for row in conn.execute(
                f"""SELECT id FROM items WHERE status = 'pending' AND id IN ({placeholders})
                    ORDER BY COALESCE(published_at, created_at), id""",
                item_ids,
            )
        ]
        now = datetime.now(timezone.utc)
        for i, item_id in enumerate(ordered_ids[1:], start=1):
            due_at = (now + timedelta(seconds=gap_seconds * i)).isoformat(timespec="seconds")
            conn.execute("UPDATE items SET next_attempt_at = ? WHERE id = ?", (due_at, item_id))


def pending_items(limit: int = 10) -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            """SELECT i.*, f.source_id, f.enabled, s.name AS source_name,
                      s.logo_filename, s.logo_alt
               FROM items i JOIN feeds f ON f.id = i.feed_id
               JOIN sources s ON s.id = f.source_id
               WHERE i.status = 'pending' AND f.enabled = 1
                 AND (i.next_attempt_at IS NULL OR i.next_attempt_at <= ?)
               ORDER BY COALESCE(i.published_at, i.created_at), i.id LIMIT ?""",
            (utc_now(), limit),
        ).fetchall()


def still_pending(item_id: int) -> bool:
    """A pause and resume during a slow batch can invalidate the in-memory list."""
    with connection() as conn:
        return conn.execute(
            """SELECT 1 FROM items i JOIN feeds f ON f.id = i.feed_id
               WHERE i.id = ? AND i.status = 'pending' AND f.enabled = 1""", (item_id,),
        ).fetchone() is not None


def mark_posted(item_id: int, bsky_uri: str) -> None:
    with connection() as conn:
        conn.execute(
            """UPDATE items SET status = 'posted', bsky_uri = ?, last_error = NULL
               WHERE id = ?""",
            (bsky_uri, item_id),
        )


def mark_post_failed(item_id: int, attempts: int, error: str, retry_at: str | None) -> bool:
    status = "failed" if retry_at is None else "pending"
    with connection() as conn:
        return bool(conn.execute(
            """UPDATE items SET status = ?, attempts = ?, next_attempt_at = ?, last_error = ?
               WHERE id = ? AND status = 'pending'""",
            (status, attempts, retry_at, error[:500], item_id),
        ).rowcount)


def claim_repost(post_uri: str, post_cid: str) -> bool:
    """Persist an at-most-once attempt before creating its Bluesky repost."""
    with connection() as conn:
        cursor = conn.execute(
            """INSERT OR IGNORE INTO repost_attempts
               (post_uri, post_cid, status, attempted_at)
               VALUES(?, ?, 'attempting', ?)""",
            (post_uri, post_cid, utc_now()),
        )
    return cursor.rowcount == 1


def seed_reposts(posts: list[tuple[str, str]]) -> int:
    """Record posts already present in the feed without attempting to repost them."""
    if not posts:
        return 0
    with connection() as conn:
        cursor = conn.executemany(
            """INSERT OR IGNORE INTO repost_attempts
               (post_uri, post_cid, status, attempted_at)
               VALUES(?, ?, 'baseline', ?)""",
            [(post_uri, post_cid, utc_now()) for post_uri, post_cid in posts],
        )
    return cursor.rowcount


def finish_repost(
    post_uri: str, repost_uri: str | None = None, error: str | None = None,
    *, filtered_reason: str | None = None,
) -> None:
    if filtered_reason is not None:
        status, error = "filtered", filtered_reason
    else:
        status = "reposted" if repost_uri else "failed"
    with connection() as conn:
        conn.execute(
            """UPDATE repost_attempts SET status = ?, repost_uri = ?, last_error = ?
               WHERE post_uri = ?""",
            (status, repost_uri, error[:500] if error else None, post_uri),
        )


def recent_posts(limit: int = 8) -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            """WITH feed_history AS (
                   SELECT i.id, i.headline, i.bsky_uri, i.status, i.last_error, i.created_at,
                          s.name AS source_name
                   FROM items i JOIN feeds f ON f.id = i.feed_id
                   JOIN sources s ON s.id = f.source_id
                   WHERE i.status IN ('posted', 'failed')
                   ORDER BY i.id DESC LIMIT ?
               )
               SELECT * FROM feed_history
               UNION ALL
               SELECT id, text, bsky_uri, status, last_error, scheduled_at, 'Original post'
               FROM originals WHERE status IN ('posted', 'failed')
               ORDER BY created_at DESC, id DESC LIMIT ?""",
            (limit, limit),
        ).fetchall()


def recent_reposts(limit: int = 10) -> list[sqlite3.Row]:
    with connection() as conn:
        return conn.execute(
            """SELECT * FROM repost_attempts WHERE status != 'baseline'
               ORDER BY attempted_at DESC, rowid DESC LIMIT ?""", (limit,)
        ).fetchall()


def counts() -> dict[str, int]:
    with connection() as conn:
        return {
            "sources": conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
            "feeds": conn.execute("SELECT COUNT(*) FROM feeds").fetchone()[0],
            "active_feeds": conn.execute("SELECT COUNT(*) FROM feeds WHERE enabled = 1").fetchone()[0],
            "posted": conn.execute("SELECT COUNT(*) FROM items WHERE status = 'posted'").fetchone()[0],
            "reposted": conn.execute("SELECT COUNT(*) FROM repost_attempts WHERE status = 'reposted'").fetchone()[0],
            "scheduled": conn.execute(
                "SELECT COUNT(*) FROM originals WHERE status IN ('scheduled', 'sending')"
            ).fetchone()[0],
            "drafts": conn.execute("SELECT COUNT(*) FROM originals WHERE status = 'draft'").fetchone()[0],
            "originals": conn.execute("SELECT COUNT(*) FROM originals WHERE status = 'posted'").fetchone()[0],
        }
