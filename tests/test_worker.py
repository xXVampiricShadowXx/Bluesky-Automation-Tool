import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import config
import db
import feeds
import outbox
import worker
from automation import DEFAULT_TEMPLATE, NEWS_TEMPLATE, FeedOptions, Filters, RepostOptions


def story(key):
    return {
        "key": f"https://example.com/{key}",
        "headline": key,
        "url": f"https://example.com/{key}",
        "published_at": None,
    }


class FeedStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.original_paths = db.INSTANCE_DIR, db.LOGO_DIR, db.DB_PATH
        self.addCleanup(self.restore_database)
        db.INSTANCE_DIR = Path(self.temp_dir.name)
        db.LOGO_DIR = db.INSTANCE_DIR / "logos"
        db.DB_PATH = db.INSTANCE_DIR / "test.sqlite3"
        db._conn = None
        db.init_db()
        source_id = db.add_source("Example", "example.webp", "Example logo")
        self.feed_id = db.add_feed(source_id, "https://example.com/rss")
        db.enable_feed_and_seed(self.feed_id, etag=None, last_modified=None, items=[])

    def restore_database(self):
        if db._conn is not None:
            db._conn.close()
            db._conn = None
        db.INSTANCE_DIR, db.LOGO_DIR, db.DB_PATH = self.original_paths

    def test_reopening_a_new_install_does_not_turn_it_into_a_news_install(self):
        db.init_db()
        self.assertEqual("", db.setting("repost_feed_uri"))
        self.assertEqual("", db.setting("repost_account_did"))
        self.assertEqual("", db.setting("post_language"))
        self.assertEqual(DEFAULT_TEMPLATE, db.setting("default_template"))
        self.assertEqual("0", db.setting("geopolitics_only"))
        self.assertEqual("0", db.setting("match_titles"))
        db.set_setting("autopost_enabled", "1")
        entries = [dict(story(str(i)), headline="Ice hockey league results this weekend",
                        sport=True, geopolitical=False) for i in range(2)]
        result = db.store_feed_items(self.feed_id, entries, "pending", etag=None, last_modified=None)
        self.assertEqual(["pending", "pending"], [s for _, s in result])

    def test_pre_upgrade_news_database_keeps_settings_and_pending_format(self):
        db.set_settings({"autopost_enabled":"1", "reposting_enabled":"1", "geopolitics_only":"0"})
        db.store_feed_items(self.feed_id, [story("pending")], "pending", etag=None, last_modified=None)
        db.seed_reposts([("old", "cid")])
        with db.connection() as conn:
            conn.execute("""DELETE FROM settings WHERE key NOT IN
                          ('autopost_enabled','reposting_enabled','geopolitics_only',
                           'story_key_version','dedup_migrated')""")
            conn.execute("ALTER TABLE feeds DROP COLUMN options")
            conn.execute("ALTER TABLE feeds DROP COLUMN preview")
            conn.execute("ALTER TABLE items DROP COLUMN post_options")
        with patch.dict(os.environ, {}, clear=True):
            db.init_db()
            db.init_db()
            self.assertEqual(config.AP_WORLD_FEED, db.repost_options().uri)
            self.assertEqual(config.LEGACY_REPOST_DID, db.repost_options().account_did)
            self.assertEqual(0, db.repost_options().limit)
        self.assertEqual("1", db.setting("autopost_enabled"))
        self.assertEqual("1", db.setting("reposting_enabled"))
        self.assertEqual("0", db.setting("geopolitics_only"))
        self.assertEqual("1", db.setting("match_titles"))
        self.assertEqual(NEWS_TEMPLATE, db.setting("default_template"))
        self.assertEqual("en", db.setting("post_language"))
        self.assertFalse(db.claim_repost("old", "cid"))
        self.assertEqual(NEWS_TEMPLATE, FeedOptions.decode(db.get_feed(self.feed_id)["options"]).template)
        self.assertIsNone(db.pending_items()[0]["post_options"])
        poster = MagicMock()
        poster.post_story.return_value = "at://did:plc:me/app.bsky.feed.post/one"
        worker.BotWorker(poster).publish_pending()
        self.assertEqual("pending", poster.post_story.call_args.kwargs["headline"])
        self.assertEqual(1, db.counts()["posted"])

    def test_per_feed_override_and_frozen_format_without_source_logo(self):
        db.set_settings({"geopolitics_only":"1", "match_titles":"1", "autopost_enabled":"1",
                         "post_language":"es"})
        options = FeedOptions(
            filters=Filters(topic="all", include="capítulo, episode", exclude="trailer"),
            template="🎧 {title}\n{summary}\n{source} {link}", card="link", similar="off",
        )
        feed = db.add_feed(None, "https://example.com/podcast", new_source="Music", options=options)
        db.enable_feed_and_seed(feed, etag=None, last_modified=None, items=[])
        titles = ["Capítulo 32", "Episode 42 trailer", "New album", "Episode 44"]
        items = [dict(story(str(i)), headline=t, geopolitical=False, summary="Excerpt", credit="AFP")
                 for i, t in enumerate(titles)]
        statuses = db.store_feed_items(feed, items, "pending", etag=None, last_modified=None)
        self.assertEqual(["pending", "filtered", "filtered", "pending"], [s for _, s in statuses])
        self.assertFalse(db.store_feed_items(self.feed_id, items, "pending", etag=None, last_modified=None))
        db.update_feed_options(feed, FeedOptions())
        db.set_setting("post_language", "en")
        poster = MagicMock()
        poster.post_story.return_value = "at://did:plc:me/app.bsky.feed.post/key"
        worker.BotWorker(poster).publish_pending()
        self.assertEqual(2, poster.post_story.call_count)
        actual = poster.post_story.call_args.kwargs
        self.assertEqual("es", actual["language"])
        self.assertEqual(options.template, actual["template"])
        self.assertEqual("link", actual["card"])
        self.assertEqual("AFP", actual["credit"])
        self.assertIsNone(actual["logo_path"])
        self.assertEqual("Excerpt", actual["summary"])

    def test_bounded_reposting_selects_newest_matches_without_backlog(self):
        db.set_setting("geopolitics_only", "1")
        poster = MagicMock()
        poster.check_repost_account.return_value = "did:plc:me"
        poster.repost.return_value = "at://did:plc:me/app.bsky.feed.repost/key"
        def post(uri, text, created="2099-01-01T00:00:00Z"):
            return SimpleNamespace(post=SimpleNamespace(
                uri=uri, cid="cid-" + uri, record=SimpleNamespace(text=text, created_at=created)
            ))
        existing = post("existing", "My Album")
        poster.get_feed.return_value = SimpleNamespace(feed=[existing], cursor="infinite")
        bot = worker.BotWorker(poster, RepostOptions(
            uri="at://did:plc:other/app.bsky.feed.generator/music",
            filters=Filters(topic="all", include="album", exclude="review"), limit=2,
        ))
        bot.set_reposting(True)
        poster.get_feed.assert_called_once()
        poster.repost.assert_not_called()
        self.assertEqual("did:plc:me", db.setting("repost_pin"))
        poster.get_feed.return_value = SimpleNamespace(feed=[
            post("review", "Album Review"), post("a", "New #Album"),
            post("b", "Album two"), post("c", "Album three"), post("misc", "Music"),
            existing, post("old", "Album", "2001-01-01T00:00:00Z"),
        ], cursor="older")
        bot.poll_custom_repost_feed()
        bot.poll_custom_repost_feed()
        self.assertEqual([("b", "cid-b", "did:plc:me"), ("a", "cid-a", "did:plc:me")],
                         [call.args for call in poster.repost.call_args_list])
        self.assertEqual(3, poster.get_feed.call_count)
        self.assertEqual(2, db.counts()["reposted"])
        self.assertEqual({"c","old","review","misc"},
                         {r["post_uri"] for r in db.recent_reposts() if r["status"] == "filtered"})

    def test_scheduling_does_not_need_autopost_or_feeds(self):
        db.delete_feed(self.feed_id)
        poster = MagicMock()
        poster.post_original.return_value = "at://did:plc:me/app.bsky.feed.post/key"
        bot = worker.BotWorker(poster)
        outbox.save("Future", account_did="did:plc:me", scheduled_at="2099-01-01T00:00:00+00:00")
        outbox.save("Private draft")
        scheduled = db.utc_now()
        post_id = outbox.save("Now", account_did="did:plc:me", scheduled_at=scheduled)
        bot.publish_scheduled()
        bot.publish_scheduled()
        poster.post_original.assert_called_once_with(
            text="Now", post_id=post_id, scheduled_at=scheduled, expected_did="did:plc:me", language="",
        )
        self.assertEqual(1, db.counts()["originals"])
        self.assertEqual(1, db.counts()["scheduled"])
        self.assertEqual(1, db.counts()["drafts"])
        self.assertEqual("Now", db.recent_posts()[0]["headline"])

    def test_cancel_and_worker_claim_are_mutually_exclusive(self):
        due = db.utc_now()
        cancelled = outbox.save("Cancel", account_did="did:plc:a", scheduled_at=due)
        self.assertTrue(outbox.cancel(cancelled))
        self.assertIsNone(outbox.claim_due())
        post_id = outbox.save("Send", account_did="did:plc:a", scheduled_at=due)
        self.assertEqual(post_id, outbox.claim_due()["id"])
        self.assertIsNone(outbox.claim_due())
        self.assertFalse(outbox.cancel(post_id))
        self.assertFalse(outbox.delete_draft(post_id))
        with self.assertRaises(ValueError):
            outbox.save("Replace", draft_id=post_id)
        db.init_db()
        self.assertEqual(post_id, outbox.claim_due()["id"])

    def test_transient_original_failure_retries_and_permanent_failure_stops(self):
        poster = MagicMock()
        bot = worker.BotWorker(poster)
        post_id = outbox.save("Send", account_did="did:plc:me", scheduled_at=db.utc_now())
        poster.post_original.side_effect = [TimeoutError("lost"), ValueError("wrong account")]
        bot.publish_scheduled()
        bot.publish_scheduled()
        self.assertEqual(1, poster.post_original.call_count)
        retry = outbox.pending()[0]
        self.assertEqual(1, retry["attempts"])
        self.assertGreater(retry["next_attempt_at"], retry["scheduled_at"])
        with db.connection() as conn:
            conn.execute("UPDATE originals SET next_attempt_at = ? WHERE id = ?", (db.utc_now(), post_id))
        bot.publish_scheduled()
        bot.publish_scheduled()
        self.assertEqual(2, poster.post_original.call_count)
        first, second = poster.post_original.call_args_list
        self.assertEqual(first, second)
        self.assertFalse(outbox.pending())
        self.assertEqual("failed", outbox.recent()[0]["status"])

    def test_batch_deduplicates_and_records_fetch_metadata(self):
        db.set_setting("autopost_enabled", "1")
        inserted = db.store_feed_items(
            self.feed_id,
            [story("first"), story("first"), story("second")],
            "pending",
            etag="etag-1",
            last_modified=None,
        )
        self.assertEqual(2, len(inserted))
        self.assertTrue(all(status == "pending" for _, status in inserted))
        self.assertEqual("etag-1", db.get_feed(self.feed_id)["etag"])
        self.assertEqual([], db.store_feed_items(
            self.feed_id, [story("first")], "pending", etag="etag-2", last_modified=None
        ))
        self.assertEqual("etag-2", db.get_feed(self.feed_id)["etag"])
        self.assertEqual(2, len(db.pending_items()))

    def test_sport_entries_are_filtered_only_when_geopolitics_only_is_enabled(self):
        db.set_setting("geopolitics_only", "1")
        body = b"""<rss version="2.0"><channel><title>Sports</title>
        <link>https://example.com/</link><item><title>Local derby</title>
        <link>https://example.com/news/sport/1</link><category>Sport</category>
        </item></channel></rss>"""
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = body
        response.geturl.return_value = "https://example.com/rss"
        response.headers = {}
        with patch.object(feeds, "_public_url_opener") as opener:
            opener.return_value.open.return_value = response
            snapshot = feeds.fetch_snapshot("https://example.com/rss")

        db.set_setting("autopost_enabled", "1")
        self.assertTrue(snapshot.entries[0]["sport"])
        inserted = db.store_feed_items(
            self.feed_id, snapshot.entries, "pending", etag=None, last_modified=None
        )
        self.assertEqual("filtered", inserted[0][1])
        self.assertEqual([], db.pending_items())

        db.set_setting("geopolitics_only", "0")
        allowed = dict(
            snapshot.entries[0],
            key="https://example.com/news/sport/2",
            url="https://example.com/news/sport/2",
        )
        inserted = db.store_feed_items(
            self.feed_id, [allowed], "pending", etag=None, last_modified=None
        )
        self.assertEqual("pending", inserted[0][1])

    def test_story_key_upgrade_rekeys_retained_seen_story_history(self):
        old_dw_key = "https://dw.com/en/old-title/a-79462926"
        old_abc_key = "https://abc.net.au/news/2026-10-02/old-title/107221348"
        first_seen_at = "2026-09-30T09:00:00+00:00"
        with db.connection() as conn:
            conn.execute(
                "INSERT INTO seen_stories(story_key, first_seen_at) VALUES(?, ?)",
                (old_dw_key, first_seen_at),
            )
            conn.execute(
                "INSERT INTO seen_stories(story_key, first_seen_at) VALUES(?, ?)",
                (old_abc_key, first_seen_at),
            )
            conn.execute(
                """INSERT INTO items
                   (feed_id, item_key, headline, article_url, status, created_at)
                   VALUES(?, ?, ?, ?, 'baseline', ?)""",
                (
                    self.feed_id,
                    old_dw_key,
                    "Old DW headline",
                    old_dw_key,
                    "2026-10-01T09:00:00+00:00",
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES('story_key_version', '3')"
            )

        db.init_db()

        with db.connection() as conn:
            stories = {
                row["story_key"]: row["first_seen_at"]
                for row in conn.execute("SELECT story_key, first_seen_at FROM seen_stories")
            }
        self.assertEqual(first_seen_at, stories["https://dw.com/a-79462926"])
        self.assertEqual(first_seen_at, stories["https://abc.net.au/news/107221348"])
        self.assertNotIn(old_dw_key, stories)
        self.assertNotIn(old_abc_key, stories)
        self.assertEqual(db.STORY_KEY_VERSION, db.setting("story_key_version"))

    def test_off_topic_stories_are_filtered_not_queued(self):
        db.set_setting("geopolitics_only", "1")
        db.set_setting("autopost_enabled", "1")
        off = dict(story("off"), geopolitical=False, topic_reason="not geopolitical")
        on = dict(story("on"), geopolitical=True)
        inserted = dict((s, i) for i, s in db.store_feed_items(
            self.feed_id, [off, on], "pending", etag=None, last_modified=None
        ))
        self.assertIn("filtered", inserted)
        self.assertIn("pending", inserted)
        self.assertEqual(1, len(db.pending_items()))
        db.set_setting("geopolitics_only", "0")
        inserted = db.store_feed_items(
            self.feed_id, [dict(off, key="k2", url="https://example.com/k2")], "pending",
            etag=None, last_modified=None,
        )
        self.assertEqual("pending", inserted[0][1])

    def test_same_story_from_another_url_is_marked_duplicate(self):
        db.set_setting("match_titles", "1")
        db.set_setting("autopost_enabled", "1")
        first = dict(story("a"), headline="Israel-bound flight diverted after fight between pilots")
        repeat = dict(story("b"), headline="Flight to Israel diverts to Saudi Arabia as pilots fight")
        development = dict(story("c"), headline="Israel names suspect in flight attack")
        statuses = [s for _, s in db.store_feed_items(
            self.feed_id, [first, repeat, development], "pending", etag=None, last_modified=None
        )]
        self.assertEqual(["pending", "duplicate", "pending"], statuses)
        with db.connection() as conn:
            reason = conn.execute("SELECT last_error FROM items WHERE status = 'duplicate'").fetchone()[0]
        self.assertIn("Israel-bound flight diverted", reason)

    def test_backup_is_readable_and_old_copies_are_pruned(self):
        backup_dir = db.INSTANCE_DIR / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        for i in range(3):
            (backup_dir / f"bot-2000010{i}-000000.sqlite3").write_bytes(b"")
        target = db.backup_database(keep=2)
        remaining = sorted(p.name for p in backup_dir.glob("bot-*.sqlite3"))
        self.assertEqual(2, len(remaining))
        self.assertIn(target.name, remaining)
        import sqlite3
        copy = sqlite3.connect(target)
        self.addCleanup(copy.close)
        self.assertEqual(1, copy.execute("SELECT COUNT(*) FROM feeds").fetchone()[0])

    def test_repost_attempts_are_persisted_at_most_once(self):
        uri = "at://did:plc:author/app.bsky.feed.post/one"
        self.assertEqual(1, db.seed_reposts([(uri, "cid-one")]))
        self.assertFalse(db.claim_repost(uri, "cid-one"))
        with db.connection() as conn:
            row = conn.execute(
                "SELECT status FROM repost_attempts WHERE post_uri = ?", (uri,)
            ).fetchone()
        self.assertEqual("baseline", row["status"])

    def test_repost_attempts_are_persisted_at_most_once_after_attempt(self):
        uri = "at://did:plc:author/app.bsky.feed.post/one"
        self.assertTrue(db.claim_repost(uri, "cid-one"))
        self.assertFalse(db.claim_repost(uri, "cid-one"))
        db.finish_repost(uri, error="network error")
        self.assertFalse(db.claim_repost(uri, "cid-one"))
        with db.connection() as conn:
            row = conn.execute(
                "SELECT status, last_error FROM repost_attempts WHERE post_uri = ?", (uri,)
            ).fetchone()
        self.assertEqual(("failed", "network error"), (row["status"], row["last_error"]))

    def test_pausing_or_disabling_feed_prevents_late_queueing(self):
        db.set_setting("autopost_enabled", "0")
        inserted = db.store_feed_items(
            self.feed_id, [story("paused")], "pending", etag=None, last_modified=None
        )
        self.assertEqual("paused", inserted[0][1])
        db.disable_feed(self.feed_id)
        self.assertEqual([], db.store_feed_items(
            self.feed_id, [story("after-disable")], "pending", etag=None, last_modified=None
        ))
        with db.connection() as conn:
            self.assertEqual(
                0, conn.execute(
                    "SELECT COUNT(*) FROM seen_stories WHERE story_key = ?",
                    (story("after-disable")["key"],),
                ).fetchone()[0]
            )

    def test_pause_during_a_slow_batch_prevents_late_retry_and_stale_sends(self):
        db.set_setting("autopost_enabled", "1")
        db.store_feed_items(self.feed_id, [story("a"), story("b")], "pending",
                            etag=None, last_modified=None)
        poster = MagicMock()

        def pause_and_resume(**_kwargs):
            db.pause_autopost()
            db.set_setting("autopost_enabled", "1")
            raise TimeoutError("Lost response")

        poster.post_story.side_effect = pause_and_resume
        worker.BotWorker(poster).publish_pending()
        poster.post_story.assert_called_once()
        with db.connection() as conn:
            self.assertEqual(["paused", "paused"], [
                r[0] for r in conn.execute("SELECT status FROM items ORDER BY id")
            ])

    def test_pause_during_match_selection_closes_claims_without_reposting(self):
        db.set_setting("reposting_enabled", "1")
        bot = worker.BotWorker()

        def results():
            yield SimpleNamespace(post=SimpleNamespace(uri="one", cid="post"))
            bot.set_reposting(False)
            yield SimpleNamespace(post=SimpleNamespace(uri="two", cid="post"))

        with patch.object(bot, "_custom_repost_feed_items", return_value=results()), \
             patch.object(bot, "_repost") as send:
            bot.poll_custom_repost_feed()
        send.assert_not_called()
        claimed, = db.recent_reposts()
        self.assertEqual("one", claimed["post_uri"])
        self.assertEqual("filtered", claimed["status"])
        self.assertEqual("Reposting paused", claimed["last_error"])

    def test_custom_feed_filters_before_reposting_and_records_skips(self):
        db.set_setting("geopolitics_only", "1")
        bot = worker.BotWorker(reposts=RepostOptions(limit=0))
        db.set_setting("reposting_enabled", "1")
        news = "Ukraine and Russia agree to ceasefire"
        games = "GTA VI sweeps the board at Game Awards"
        posts = [
            SimpleNamespace(uri="article", cid="1", record=SimpleNamespace(text=news),
                            embed=SimpleNamespace(external=SimpleNamespace(title=games))),
            SimpleNamespace(uri="text", cid="2", record=SimpleNamespace(text=news)),
            SimpleNamespace(uri="empty", cid="3"),
            SimpleNamespace(uri="tags", cid="4", record=SimpleNamespace(
                text=games + " #Ukraine #war https://example.org/Ukraine/war")),
            SimpleNamespace(uri="card", cid="5", record=SimpleNamespace(
                text="Read more", embed=SimpleNamespace(external=SimpleNamespace(title=news)))),
        ]
        with patch.object(bot, "_custom_repost_feed_items", return_value=[
            SimpleNamespace(post=p) for p in posts
        ]), patch.object(bot._publisher, "repost", return_value="sent") as send:
            bot.poll_custom_repost_feed()
            db.set_setting("geopolitics_only", "0")
            posts.append(SimpleNamespace(uri="unfiltered", cid="6", record=SimpleNamespace(text=games)))
            bot._custom_repost_feed_items.return_value = [SimpleNamespace(post=p) for p in posts]
            bot.poll_custom_repost_feed()
            self.assertEqual(["card", "text", "unfiltered"], [c.args[0] for c in send.call_args_list])
        with db.connection() as conn:
            skipped = conn.execute("SELECT post_uri FROM repost_attempts WHERE status='filtered'")
            self.assertEqual({"article", "tags", "empty"}, {r[0] for r in skipped})

    def test_bad_batch_rolls_back_seen_keys_and_feed_metadata(self):
        with self.assertRaises(KeyError):
            db.store_feed_items(
                self.feed_id,
                [story("first"), {"key": "https://example.com/bad"}],
                "pending",
                etag="should-not-stick",
                last_modified=None,
            )
        with db.connection() as conn:
            self.assertEqual(0, conn.execute("SELECT COUNT(*) FROM seen_stories").fetchone()[0])
        self.assertIsNone(db.get_feed(self.feed_id)["etag"])

    def test_staggering_uses_publication_order_not_arrival_order(self):
        db.set_setting("autopost_enabled", "1")
        newer = {**story("newer"), "published_at": "2026-10-01T10:00:00+00:00"}
        older = {**story("older"), "published_at": "2026-10-01T09:00:00+00:00"}
        inserted = db.store_feed_items(
            self.feed_id, [newer, older], "pending", etag=None, last_modified=None
        )
        db.stagger_pending([item_id for item_id, _ in inserted], 30)
        with db.connection() as conn:
            rows = conn.execute(
                "SELECT headline, next_attempt_at FROM items ORDER BY published_at"
            ).fetchall()
        self.assertEqual("older", rows[0]["headline"])
        self.assertIsNone(rows[0]["next_attempt_at"])
        self.assertGreater(
            datetime.fromisoformat(rows[1]["next_attempt_at"]), datetime.now(timezone.utc)
        )


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.bot = worker.BotWorker(reposts=RepostOptions(
            uri="at://did:plc:creator/app.bsky.feed.generator/example",
            account_did="did:plc:account", limit=0,
        ))
        self.bot._last_backup_at = worker.time.time()  # never touch the real database
        self.feed = {
            "id": 12, "url": "https://example.com/rss", "etag": None,
            "last_modified": None, "last_error": None, "source_name": "Example",
        }

    def test_health_reports_stalled_or_dead_loops(self):
        self.assertFalse(self.bot.health()["ok"])  # threads never started
        alive = SimpleNamespace(is_alive=lambda: True)
        self.bot._thread = self.bot._post_thread = self.bot._repost_thread = alive
        self.bot._schedule_thread = alive
        now = worker.time.time()
        self.bot.last_poll_finished_at = now
        self.bot.last_publish_check_at = now
        self.bot.last_schedule_check_at = now
        self.bot.last_repost_poll_finished_at = now
        self.assertTrue(self.bot.health()["ok"])
        self.bot.last_schedule_check_at = now - 3600
        self.assertTrue(self.bot.health()["scheduler"]["stalled"])
        self.assertFalse(self.bot.health()["ok"])
        self.bot.last_schedule_check_at = now
        self.bot.last_poll_finished_at = now - 3600
        state = self.bot.health()
        self.assertFalse(state["ok"])
        self.assertTrue(state["poller"]["stalled"])

    def test_failed_first_fetch_still_establishes_baseline(self):
        with patch.object(worker.db, "setting", return_value="1"), \
             patch.object(worker.db, "enabled_feeds", return_value=[self.feed]), \
             patch.object(worker.db, "update_feed_fetch"), \
             patch.object(worker.db, "add_event"), \
             patch.object(worker, "fetch_snapshot", side_effect=RuntimeError("offline")):
            self.bot.poll_enabled_feeds()
        self.assertNotIn(12, self.bot._caught_up_feed_ids)

        snapshot = SimpleNamespace(
            not_modified=False, entries=[story("old")], etag=None, last_modified=None
        )
        with patch.object(worker.db, "setting", return_value="1"), \
             patch.object(worker.db, "enabled_feeds", return_value=[self.feed]), \
             patch.object(worker.db, "store_feed_items", return_value=[(1, "baseline")]) as store, \
             patch.object(worker.db, "add_event"), \
             patch.object(worker, "fetch_snapshot", return_value=snapshot):
            self.bot.poll_enabled_feeds()
        self.assertEqual("baseline", store.call_args.args[2])
        self.assertIn(12, self.bot._caught_up_feed_ids)

    def test_recovery_does_not_prevent_other_feed_from_staggering(self):
        self.bot._caught_up_feed_ids.add(13)
        second_feed = {**self.feed, "id": 13, "url": "https://example.com/other"}
        snapshot = SimpleNamespace(not_modified=False, entries=[], etag=None, last_modified=None)
        with patch.object(worker.db, "setting", return_value="1"), \
             patch.object(worker.db, "enabled_feeds", return_value=[self.feed, second_feed]), \
             patch.object(
                 worker.db, "store_feed_items",
                 side_effect=lambda feed_id, *args, **kwargs:
                 [] if feed_id == 12 else [(1, "pending"), (2, "pending")]
             ), \
             patch.object(worker.db, "stagger_pending") as stagger, \
             patch.object(worker.db, "add_event"), \
             patch.object(worker, "fetch_snapshot", return_value=snapshot):
            self.bot.poll_enabled_feeds()
        stagger.assert_called_once_with([1, 2], worker.POLL_SECONDS / 2)

    def test_slow_publishing_does_not_block_polling(self):
        posting = threading.Event()
        release = threading.Event()
        polled_while_posting = threading.Event()
        scheduled_while_posting = threading.Event()
        poll_count = 0
        self.addCleanup(release.set)

        def block_post():
            posting.set()
            release.wait(3)

        def record_poll():
            nonlocal poll_count
            poll_count += 1
            if posting.is_set() and not release.is_set():
                polled_while_posting.set()

        def record_scheduled():
            if posting.is_set() and not release.is_set():
                scheduled_while_posting.set()

        with patch.object(worker.db, "setting", return_value="1"), \
             patch.object(worker, "POLL_SECONDS", 0.05), \
             patch.object(worker, "POST_CHECK_SECONDS", 0.05), \
             patch.object(self.bot, "poll_enabled_feeds", side_effect=record_poll), \
             patch.object(self.bot, "publish_pending", side_effect=block_post), \
             patch.object(self.bot, "publish_scheduled", side_effect=record_scheduled), \
             patch.object(self.bot, "activate_custom_repost_feed"), \
             patch.object(self.bot, "poll_custom_repost_feed"):
            self.bot.start()
            try:
                self.assertTrue(posting.wait(2))
                self.assertTrue(polled_while_posting.wait(2))
                self.assertTrue(scheduled_while_posting.wait(2))
                self.assertGreaterEqual(poll_count, 2)
            finally:
                self.bot._stop.set()
                release.set()
                self.bot._thread.join(3)
                self.bot._post_thread.join(3)
                self.bot._schedule_thread.join(3)
                self.bot._repost_thread.join(3)

    def test_publisher_waits_for_completed_poll_before_reading_new_items(self):
        entered_poll = threading.Event()
        release_poll = threading.Event()
        read_pending = threading.Event()
        self.addCleanup(release_poll.set)

        def block_poll():
            entered_poll.set()
            release_poll.wait(3)

        def record_pending(*args, **kwargs):
            read_pending.set()
            return []

        with patch.object(self.bot, "_poll_enabled_feeds", side_effect=block_poll), \
             patch.object(worker.db, "pending_items", side_effect=record_pending):
            polling = threading.Thread(target=self.bot.poll_enabled_feeds)
            posting = threading.Thread(target=self.bot.publish_pending)
            polling.start()
            try:
                self.assertTrue(entered_poll.wait(2))
                posting.start()
                self.assertFalse(read_pending.wait(0.05))
            finally:
                release_poll.set()
                polling.join(3)
                if posting.ident is not None:
                    posting.join(3)
            self.assertTrue(read_pending.is_set())

    def test_custom_feed_reposts_oldest_first_and_skips_failed_attempts(self):
        oldest = SimpleNamespace(post=SimpleNamespace(
            uri="at://did:plc:author/app.bsky.feed.post/oldest", cid="cid-oldest",
            record=SimpleNamespace(text="Russia and Ukraine agree to ceasefire")
        ))
        middle = SimpleNamespace(post=SimpleNamespace(
            uri="at://did:plc:author/app.bsky.feed.post/middle", cid="cid-middle",
            record=SimpleNamespace(text="Russia and Ukraine agree to ceasefire")
        ))
        newest = SimpleNamespace(post=SimpleNamespace(
            uri="at://did:plc:author/app.bsky.feed.post/newest", cid="cid-newest",
            record=SimpleNamespace(text="Russia and Ukraine agree to ceasefire")
        ))
        attempted = set()
        reposted = []
        failures = []

        def claim(uri, _cid):
            if uri in attempted:
                return False
            attempted.add(uri)
            return True

        def repost(uri, cid, expected_did):
            self.assertEqual("did:plc:account", expected_did)
            if uri.endswith("/middle"):
                raise RuntimeError("post was deleted")
            reposted.append((uri, cid))
            return f"at://did:plc:account/app.bsky.feed.repost/{cid}"

        self.bot._publisher.check_repost_account = MagicMock()
        self.bot._publisher.get_feed = MagicMock(side_effect=lambda _uri, cursor:
            SimpleNamespace(feed=[newest, middle], cursor="older")
            if cursor is None else SimpleNamespace(feed=[oldest], cursor=None)
        )
        self.bot._publisher.repost = MagicMock(side_effect=repost)
        with patch.object(worker.db, "setting", return_value="1"), \
             patch.object(worker.db, "claim_repost", side_effect=claim), \
             patch.object(worker.db, "finish_repost") as finish, \
             patch.object(worker.db, "add_event", side_effect=lambda level, message:
                          failures.append((level, message)) if level == "error" else None):
            self.bot.poll_custom_repost_feed()
            self.assertEqual(
                [
                    ("at://did:plc:author/app.bsky.feed.post/oldest", "cid-oldest"),
                    ("at://did:plc:author/app.bsky.feed.post/newest", "cid-newest"),
                ],
                reposted,
            )
            self.assertEqual(
                ["at://did:plc:author/app.bsky.feed.post/oldest",
                 "at://did:plc:author/app.bsky.feed.post/middle",
                 "at://did:plc:author/app.bsky.feed.post/newest"],
                [call.args[0] for call in finish.call_args_list],
            )
            self.assertEqual(1, len(failures))
            self.assertIn("will not be retried", failures[0][1])
            self.assertEqual(
                [None, "older"],
                [call.args[1] for call in self.bot._publisher.get_feed.call_args_list],
            )
            self.bot.poll_custom_repost_feed()
            self.assertEqual(3, self.bot._publisher.repost.call_count)

    def test_custom_feed_poll_stops_when_reposting_is_paused(self):
        posts = [
            SimpleNamespace(post=SimpleNamespace(
                   uri=f"at://did:plc:author/app.bsky.feed.post/{name}", cid=f"cid-{name}",
                   record=SimpleNamespace(text="Russia and Ukraine agree to ceasefire")
            ))
            for name in ("newer", "older")
        ]
        self.bot._publisher.check_repost_account = MagicMock()
        self.bot._publisher.get_feed = MagicMock(
            return_value=SimpleNamespace(feed=posts, cursor=None)
        )
        self.bot._publisher.repost = MagicMock(return_value="repost-uri")

        with patch.object(worker.db, "setting", side_effect=["1", "1", "0"]), \
                patch.object(worker.db, "claim_repost", return_value=True), \
                patch.object(worker.db, "finish_repost"), \
                patch.object(worker.db, "add_event"):
            self.bot.poll_custom_repost_feed()

        self.assertEqual(1, self.bot._publisher.repost.call_count)

    def test_custom_feed_baseline_skips_every_post_already_present(self):
        oldest = SimpleNamespace(post=SimpleNamespace(
            uri="at://did:plc:author/app.bsky.feed.post/oldest", cid="cid-oldest",
            record=SimpleNamespace(text="Russia and Ukraine agree to ceasefire")
        ))
        newest = SimpleNamespace(post=SimpleNamespace(
            uri="at://did:plc:author/app.bsky.feed.post/newest", cid="cid-newest",
            record=SimpleNamespace(text="Russia and Ukraine agree to ceasefire")
        ))
        self.bot._publisher.check_repost_account = MagicMock()
        self.bot._publisher.get_feed = MagicMock(side_effect=(
            SimpleNamespace(feed=[newest], cursor="older"),
            SimpleNamespace(feed=[oldest], cursor=None),
        ))
        with patch.object(self.bot._publisher, "repost") as repost, \
             patch.object(worker.db, "seed_reposts", return_value=2) as seed, \
             patch.object(worker.db, "add_event"):
            count = self.bot.activate_custom_repost_feed()
        self.assertEqual(2, count)
        self.assertTrue(self.bot._repost_caught_up)
        self.assertEqual(
            [("at://did:plc:author/app.bsky.feed.post/newest", "cid-newest"),
             ("at://did:plc:author/app.bsky.feed.post/oldest", "cid-oldest")],
            seed.call_args.args[0],
        )
        repost.assert_not_called()

    def test_first_enabled_repost_poll_only_establishes_a_baseline(self):
        def baseline():
            self.bot._repost_caught_up = True
            self.bot._stop.set()

        with patch.object(worker.db, "setting", return_value="1"), \
             patch.object(self.bot, "activate_custom_repost_feed", side_effect=baseline) as activate, \
             patch.object(self.bot, "poll_custom_repost_feed") as poll, \
             patch.object(worker, "REPOST_POLL_SECONDS", 0):
            self.bot._run_reposts()
        activate.assert_called_once_with()
        poll.assert_not_called()


if __name__ == "__main__":
    unittest.main()
