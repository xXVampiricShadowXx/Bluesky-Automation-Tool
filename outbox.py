"""Durable, account-bound drafts and scheduled posts, independent of RSS."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import db
from post_text import validate_text


def scheduled_time(local_value: str, offset_minutes: str) -> str:
    """Convert a datetime-local value using the browser offset for that date."""
    try:
        local = datetime.strptime(local_value, "%Y-%m-%dT%H:%M")
        offset = int(offset_minutes)
        if abs(offset) > 14 * 60:
            raise ValueError
        utc = local.replace(tzinfo=timezone.utc) + timedelta(minutes=offset)
    except (ValueError, OverflowError):
        raise ValueError("Choose a valid date and time.") from None
    if utc <= datetime.now(timezone.utc):
        raise ValueError("Choose a future time, or use Post now.")
    return utc.isoformat(timespec="seconds")


def save(
    text: str, *, draft_id: int | None = None, scheduled_at: str | None = None,
    account_did: str | None = None, language: str = "", submission_key: str | None = None,
) -> int | None:
    """Return None if the browser already submitted this new post."""
    validate_text(text)
    if scheduled_at and not account_did:
        raise ValueError("Connect a Bluesky account before scheduling.")
    status = "scheduled" if scheduled_at else "draft"
    values = (text, status, account_did, language, scheduled_at, scheduled_at)
    with db.connection() as conn:
        if draft_id is not None:
            updated = conn.execute(
                """UPDATE originals SET text = ?, status = ?, account_did = ?, language = ?,
                   scheduled_at = ?, next_attempt_at = ?
                   WHERE id = ? AND status = 'draft'""", (*values, draft_id),
            )
            if not updated.rowcount:
                raise ValueError("This draft has already been scheduled or removed.")
            return draft_id
        cursor = conn.execute(
            """INSERT INTO originals(text, status, account_did, language, scheduled_at,
               next_attempt_at, created_at, submission_key) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(submission_key) DO NOTHING""",
            (*values, db.utc_now(), submission_key),
        )
        return int(cursor.lastrowid) if cursor.rowcount else None


def get_draft(post_id: int) -> sqlite3.Row | None:
    with db.connection() as conn:
        return conn.execute(
            "SELECT * FROM originals WHERE id = ? AND status = 'draft'", (post_id,)
        ).fetchone()


def pending() -> list[sqlite3.Row]:
    with db.connection() as conn:
        return conn.execute(
            """SELECT * FROM originals WHERE status IN ('draft', 'scheduled', 'sending')
               ORDER BY scheduled_at IS NULL, scheduled_at, id DESC"""
        ).fetchall()


def recent() -> list[sqlite3.Row]:
    with db.connection() as conn:
        return conn.execute(
            """SELECT * FROM originals WHERE status IN ('posted', 'failed')
               ORDER BY scheduled_at DESC, id DESC LIMIT 10"""
        ).fetchall()


def cancel(post_id: int) -> bool:
    """An in-flight delivery cannot safely be cancelled or turned back into a draft."""
    with db.connection() as conn:
        return bool(conn.execute(
            """UPDATE originals SET status = 'draft', scheduled_at = NULL, account_did = NULL,
               next_attempt_at = NULL, attempts = 0, last_error = NULL
               WHERE id = ? AND status = 'scheduled'""", (post_id,),
        ).rowcount)


def delete_draft(post_id: int) -> bool:
    with db.connection() as conn:
        return bool(conn.execute(
            "DELETE FROM originals WHERE id = ? AND status = 'draft'", (post_id,)
        ).rowcount)


def claim_due() -> sqlite3.Row | None:
    """Claim just one post, leaving later posts cancellable while it sends."""
    with db.connection() as conn:
        return conn.execute(
            """UPDATE originals SET status = 'sending'
               WHERE id = (
                   SELECT id FROM originals WHERE status = 'scheduled' AND next_attempt_at <= ?
                   ORDER BY next_attempt_at, id LIMIT 1
               ) RETURNING *""", (db.utc_now(),)
        ).fetchone()


def finish(
    post_id: int, *, uri: str | None = None, error: str | None = None, retry_at: str | None = None
) -> None:
    status = "posted" if uri else "scheduled" if retry_at else "failed"
    with db.connection() as conn:
        conn.execute(
            """UPDATE originals SET status = ?, bsky_uri = ?, last_error = ?, next_attempt_at = ?,
               attempts = attempts + 1 WHERE id = ? AND status = 'sending'""",
            (status, uri, error[:500] if error else None, retry_at, post_id),
        )
