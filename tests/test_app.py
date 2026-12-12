import errno
import io
import os
import re
import runpy
import signal
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from dotenv import dotenv_values

import automation
import config
import db
import feeds
import logos
import outbox
import publisher
from worker import BotWorker


APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.original_paths = db.INSTANCE_DIR, db.LOGO_DIR, db.DB_PATH
        self.original_connection = db._conn
        self.addCleanup(self.restore_database)
        db.INSTANCE_DIR = Path(self.temp_dir.name)
        db.LOGO_DIR = db.INSTANCE_DIR / "logos"
        db.DB_PATH = db.INSTANCE_DIR / "test.sqlite3"
        db._conn = None

    def restore_database(self):
        if db._conn is not None:
            db._conn.close()
        db._conn = self.original_connection
        db.INSTANCE_DIR, db.LOGO_DIR, db.DB_PATH = self.original_paths

    def load_app(self, environment=None, run_name=None):
        with patch.dict(os.environ, environment or {}, clear=True), \
             patch("dotenv.load_dotenv"), \
             patch.object(db, "acquire_worker_lock"), patch("atexit.register"), \
             patch.object(BotWorker, "start"):
            module = runpy.run_path(str(APP_PATH), run_name=run_name)
            module["app"].config.update(TESTING=True, ACCOUNT_FILE=db.INSTANCE_DIR / ".env")
            return module

    def test_another_worker_cannot_claim_the_same_data_folder(self):
        with db.acquire_worker_lock():
            with self.assertRaises((PermissionError, BlockingIOError)):
                db.acquire_worker_lock()
        with db.acquire_worker_lock():
            pass

    def dashboard(self, environment=None):
        self.module = self.load_app(environment)
        self.client = self.module["app"].test_client()
        # Settings always has a CSRF-protected form, including for Docker.
        self.client.get("/?view=settings")
        with self.client.session_transaction() as session:
            self.token = session["csrf_token"]

    def submit(self, path, **fields):
        return self.client.post(
            path, data={"csrf_token": self.token, **fields}, follow_redirects=True
        )

    def test_dashboard_links_to_project_guides_and_keeps_news_help_contextual(self):
        self.dashboard()
        for view in ("overview", "compose", "feeds", "reposts", "settings"):
            with self.subTest(view=view):
                page = self.client.get(f"/?view={view}").get_data(as_text=True)
                for guide in ("workflows", "setup"):
                    self.assertIn(f'href="{config.REPO_URL}/blob/main/docs/{guide}.md"', page)
        page = self.client.get("/?view=reposts").data
        self.assertIn(b"AP World News", page)
        self.assertNotIn(b"The geopolitics filter checks", page)
        db.set_setting("geopolitics_only", "1")
        self.assertIn(b"The geopolitics filter checks", self.client.get("/?view=reposts").data)

    def test_first_run_verifies_and_saves_only_the_local_account(self):
        self.dashboard()
        env_path = db.INSTANCE_DIR / ".env"
        env_path.write_text("# My config\nBOT_NAME=Studio\nBLUESKY_HANDLE=\nAPP_PORT=5678\n")
        fake = "test-test-test-test"
        with patch.object(publisher, "Client") as factory:
            client = factory.return_value
            response = self.submit("/settings/connect", handle=" @Studio.Example ", app_password=fake)
            client.login.assert_called_once_with("studio.example", fake)
            client.com.atproto.server.get_session.assert_called_once()
            client.com.atproto.repo.create_record.assert_not_called()
        self.assertIn(b"Connected @studio.example", response.data)
        self.assertNotIn(fake.encode(), response.data)
        self.assertTrue(self.module["worker"]._publisher.configured)
        self.assertIs(self.module["publisher"], self.module["worker"]._publisher)
        self.assertEqual({
            "BOT_NAME": "Studio", "BLUESKY_HANDLE": "studio.example",
            "APP_PORT": "5678", "BLUESKY_APP_PASSWORD": fake,
        }, dotenv_values(env_path))
        self.assertTrue(env_path.read_text().startswith("# My config\n"))
        self.assertEqual("0", db.setting("autopost_enabled"))
        self.assertEqual("0", db.setting("reposting_enabled"))
        with db.connection() as conn:
            self.assertNotIn(fake, "\n".join(conn.iterdump()))
        self.assertEqual(403, self.submit("/settings/connect", handle="other.example", app_password=fake).status_code)
        self.assertEqual("studio.example", dotenv_values(env_path)["BLUESKY_HANDLE"])

    def test_connection_errors_do_not_echo_or_save_credentials(self):
        self.dashboard()
        fake = "test-test-test-test"
        with patch.object(publisher.BlueskyPublisher, "check_connection", side_effect=ValueError(fake)) as check:
            for handle, password in [
                ("invalid\nBOT_NAME=test", fake), ("valid.example", "not-an-app-password"),
                ("valid.example", fake),
            ]:
                response = self.submit("/settings/connect", handle=handle, app_password=password)
                self.assertNotIn(password.encode(), response.data)
            check.assert_called_once()
        self.assertFalse((db.INSTANCE_DIR / ".env").exists())
        self.assertFalse(self.module["publisher"].configured)
        self.assertFalse(list(db.list_events()))

    def test_credential_setup_is_local_only_and_respects_managed_credentials(self):
        for env in (
            {"APP_HOST":"0.0.0.0", "ALLOW_OPEN_DASHBOARD":"1"},
            {"BLUESKY_HANDLE":"managed.example", "BLUESKY_APP_PASSWORD":"managed"},
        ):
            self.dashboard(env)
            self.assertNotIn(b'name="app_password"', self.client.get("/").data)
            self.assertEqual(403, self.submit("/settings/connect").status_code)
        self.dashboard()
        remote = self.client.post("/settings/connect", data={"csrf_token": self.token},
                                  environ_overrides={"REMOTE_ADDR":"192.0.2.1"})
        self.assertEqual(403, remote.status_code)
        for path in ("/settings/connect", "/settings/defaults", "/settings/reposts",
                     "/posts/save", "/posts/1/cancel", "/posts/1/delete", "/feeds/1/settings"):
            self.assertEqual(400, self.client.post(path).status_code, path)

    def test_website_discovery_offers_choices_and_keeps_the_selected_profile(self):
        self.dashboard()
        source_id = db.add_source("My project")
        choices = {"https://example.org/notes": "Notes", "https://example.org/code": "Code"}
        site = feeds.FeedSnapshot("", "https://example.org", [], None, None, alternatives=choices)
        feed = feeds.FeedSnapshot("Code", "", [dict(headline="v2", url="https://example.org/2")],
                                  "etag", None)
        fetch = MagicMock(side_effect=[site, feed])
        with patch.dict(self.module["add_feed"].__globals__, {"fetch_snapshot": fetch}):
            response = self.submit("/feeds/add", url="https://example.org", source_id=source_id)
            self.assertIn(b"Choose a feed", response.data)
            self.assertIn(b"Use Notes", response.data)
            self.assertIn(b"Use Code", response.data)
            self.assertFalse(db.list_feeds())
            self.submit("/feeds/add", url="https://example.org/code", source_id=source_id, choice="1")
            fetch.assert_called_with("https://example.org/code", discover=False)
        added, = db.list_feeds()
        self.assertEqual("https://example.org/code", added["url"])
        self.assertEqual(source_id, added["source_id"])
        self.assertFalse(added["enabled"])

    def test_one_advertised_feed_gets_one_check_and_starts_paused(self):
        self.dashboard()
        choices = {"https://example.org/feed": "Podcast"}
        site = feeds.FeedSnapshot("", "https://example.org", [], None, None, alternatives=choices)
        feed = feeds.FeedSnapshot("Songs", "", [dict(headline="Track 1", url="https://example.org/1")],
                                  None, None)
        fetch = MagicMock(side_effect=[site, feed])
        with patch.dict(self.module["add_feed"].__globals__, {"fetch_snapshot": fetch}):
            response = self.submit("/feeds/add", url="https://example.org", name="My podcast")
            self.assertIn(b"Track 1", response.data)
            fetch.assert_called_with("https://example.org/feed")
        added, = db.list_feeds()
        self.assertEqual(2, fetch.call_count)
        self.assertEqual("https://example.org/feed", added["url"])
        self.assertEqual("My podcast", added["source_name"])
        self.assertFalse(added["enabled"])

    def test_one_url_setup_and_live_preview_have_no_publishing_side_effects(self):
        self.dashboard()
        item = dict(
            headline="Morning mix", url="https://example.org/mix", credit="AFP",
            key="https://example.org/mix", summary="Sounds of the city", geopolitical=False,
        )
        snapshot = feeds.FeedSnapshot("Radio", "", [item], "etag", None)
        with patch.dict(self.module["add_feed"].__globals__, {"fetch_snapshot": lambda url, **kw: snapshot}):
            response = self.submit("/feeds/add", url="https://example.org/mix.rss")
            self.assertIn(b"Morning mix", response.data)
            self.assertIn(b"Radio, with AFP", response.data)
            self.assertEqual(0, db.counts()["active_feeds"])
            self.assertEqual("", db.list_sources()[0]["logo_filename"])
            dup = self.submit("/feeds/add", url="https://example.org/mix.rss")
            self.assertIn(b"already connected", dup.data)
            self.assertEqual(1, db.counts()["sources"])
        feed_id = db.list_feeds()[0]["id"]
        url = f"/feeds/{feed_id}/settings"
        original = db.get_feed(feed_id)["options"]
        changes = dict(template="{title} | {source}\n{summary}\n{link}", topic="all",
                       include="mix", exclude="City", similar="off", card="link")
        result = self.submit(url, intent="live", **changes)
        self.assertEqual("Morning mix | Radio, with AFP\nSounds of the city\nexample.org", result.json["text"])
        self.assertIsNone(result.json["reason"])
        self.assertEqual(original, db.get_feed(feed_id)["options"])
        invalid = self.submit(url, intent="save", template="Keep my wording {title}", **{
            field: value for field, value in changes.items() if field != "template"
        })
        self.assertIn(b"Keep my wording {title}", invalid.data)
        self.assertIn(b'value="mix"', invalid.data)
        self.assertIn(b"have not been saved", invalid.data)
        self.assertIn(b"exactly once each", invalid.data)
        self.assertEqual(original, db.get_feed(feed_id)["options"])
        self.assertIn(b"Morning mix", self.client.get("/?view=feeds").data)
        self.submit(url, intent="save", **changes)
        self.assertEqual(automation.FeedOptions.from_form(changes),
                         automation.FeedOptions.decode(db.get_feed(feed_id)["options"]))
        self.assertEqual(0, db.counts()["active_feeds"])
        with db.connection() as conn:
            self.assertEqual(0, conn.execute("SELECT count(*) FROM seen_stories").fetchone()[0])
        with patch("worker.fetch_snapshot", return_value=snapshot):
            self.submit(f"/feeds/{feed_id}/toggle")
        self.assertEqual(1, db.counts()["active_feeds"])
        self.assertEqual([], db.pending_items())

    def test_sources_can_be_added_and_removed_with_or_without_a_logo(self):
        self.dashboard()
        self.submit("/sources/add", name="Studio")
        self.submit("/sources/add", name="Channel", logo_alt="Channel icon",
                    logo=(io.BytesIO(logos.generated_logo("C")), "channel.png"))
        self.submit("/sources/add", name="Invalid", logo=(io.BytesIO(b"oops"), "invalid.png"))
        channel, studio = db.list_sources()
        self.assertEqual("", studio["logo_filename"])
        self.assertEqual("Channel icon", channel["logo_alt"])
        self.assertTrue((db.LOGO_DIR / channel["logo_filename"]).is_file())
        for source in (studio, channel):
            db.add_feed(source["id"], "https://example.org/" + source["name"])
            response = self.submit(f"/sources/{source['id']}/delete")
            self.assertIn(b"connected feeds were removed", response.data)
        self.assertFalse(db.list_feeds())
        self.assertFalse(list(db.LOGO_DIR.iterdir()))

    def test_edit_the_auto_created_profile_without_recreating_feeds_or_queued_credit(self):
        self.dashboard()
        feed = db.add_feed(None, "https://example.org/rss", new_source="Podcast")
        source_id = db.get_feed(feed)["source_id"]
        other = db.add_feed(source_id, "https://example.org/extra")
        db.enable_feed_and_seed(feed, items=[], etag=None, last_modified=None)
        db.set_setting("autopost_enabled", "1")
        db.store_feed_items(feed, [dict(key="key", headline="Unchanged", url="https://example.org/1")],
                            "pending", etag=None, last_modified=None)
        page = self.client.get(f"/?view=feeds&profile={source_id}")
        path = f"/sources/{source_id}/edit"
        self.assertIn(path.encode(), page.data)
        self.submit(path, name="Radio", logo_alt="Radio icon",
                    logo=(io.BytesIO(logos.generated_logo("R")), "radio.png"))
        logo = db.LOGO_DIR / db.get_feed(feed)["logo_filename"]
        self.assertTrue(logo.is_file())
        self.assertEqual("Radio icon", db.get_feed(other)["logo_alt"])
        self.assertEqual("Radio", db.get_feed(other)["source_name"])
        self.submit(path, name="Studio", logo_alt="Studio icon")
        self.assertEqual("Studio", db.get_feed(feed)["source_name"])
        self.assertEqual(1, db.get_feed(feed)["enabled"])
        self.assertTrue(logo.is_file())
        self.submit(path, name="Bad", remove_logo="1", logo=(io.BytesIO(b"test"), "oops.png"))
        self.assertEqual("Studio", db.get_feed(feed)["source_name"])
        self.assertTrue(logo.is_file())
        self.submit(path, name="Studio", remove_logo="1")
        self.assertFalse(logo.exists())
        self.assertEqual("", db.get_feed(other)["logo_filename"])
        with patch.object(self.module["publisher"], "post_story", return_value="uri") as post:
            self.module["worker"].publish_pending()
        self.assertEqual("Podcast", post.call_args.kwargs["source_name"])
        self.assertEqual(1, db.counts()["posted"])

    def test_edit_defaults_does_not_rewrite_existing_formats(self):
        self.dashboard()
        source_id = db.add_source("Example")
        old = db.add_feed(source_id, "https://example.org/old")
        self.submit("/settings/defaults", default_template=automation.NEWS_TEMPLATE.replace("\n", "\r\n"),
                    language="fr", geopolitics_only="1", match_titles="1")
        new = db.add_feed(source_id, "https://example.org/new")
        self.assertEqual("1", db.setting("geopolitics_only"))
        self.assertEqual("1", db.setting("match_titles"))
        self.assertEqual("fr", db.setting("post_language"))
        self.assertEqual(automation.DEFAULT_TEMPLATE, automation.FeedOptions.decode(db.get_feed(old)["options"]).template)
        self.assertEqual(automation.NEWS_TEMPLATE, automation.FeedOptions.decode(db.get_feed(new)["options"]).template)
        self.submit("/settings/defaults", default_template=automation.DEFAULT_TEMPLATE, language="invalid")
        self.assertEqual("fr", db.setting("post_language"))
        self.assertEqual("1", db.setting("match_titles"))

    def test_explicit_environment_wins_over_repost_form_and_loads_at_startup(self):
        uri = "at://did:plc:maker/app.bsky.feed.generator/curated"
        self.dashboard({"BLUESKY_REPOST_FEED_URI": uri, "BLUESKY_REPOST_ACCOUNT_DID":"did:plc:owner"})
        self.submit("/settings/reposts", did="did:plc:other", uri="https://example.org")
        options = self.module["worker"].reposts
        self.assertEqual(uri, options.uri)
        self.assertEqual("did:plc:owner", options.account_did)
        self.assertEqual("0", db.setting("reposting_enabled"))

    def test_repeat_pause_from_a_stale_tab_cannot_restart_any_automation(self):
        self.dashboard({"BLUESKY_HANDLE": "studio.example", "BLUESKY_APP_PASSWORD": "fake"})
        feed_id = db.add_feed(None, "https://example.org/podcast", new_source="Studio")
        db.enable_feed_and_seed(feed_id, items=[], etag=None, last_modified=None)
        db.set_settings({"autopost_enabled": "1", "reposting_enabled": "1"})
        page = self.client.get("/?view=feeds")
        self.assertEqual(2, page.data.count(b'name="enabled" value="0"'))
        worker = self.module["worker"]
        with patch.object(worker, "activate_feed") as activate, \
             patch.object(worker, "activate_custom_repost_feed") as repost, \
             patch.object(worker._publisher, "check_connection") as check:
            for _ in range(2):
                for path in ("/settings/toggle-autopost", "/settings/toggle-reposting",
                             f"/feeds/{feed_id}/toggle"):
                    self.submit(path, enabled="0")
            activate.assert_not_called()
            repost.assert_not_called()
            check.assert_not_called()
        self.assertEqual(0, db.get_feed(feed_id)["enabled"])
        self.assertEqual("0", db.setting("autopost_enabled"))
        self.assertEqual("0", db.setting("reposting_enabled"))

    def test_repost_preview_uses_real_rules_without_a_login_or_saved_changes(self):
        self.dashboard()
        previous = db.repost_options()
        feed = "at://did:plc:studio/app.bsky.feed.generator/releases"
        samples = [SimpleNamespace(post=SimpleNamespace(
            record=SimpleNamespace(text=text), uri=f"at://did:plc:owner/app.bsky.feed.post/{i}", cid="cid"
        )) for i, text in enumerate(["First #Release", "Release beta", "Photos", "New version",
                                      "Version 2", "Outside sample"])]
        account = self.module["publisher"]
        with patch.object(account, "_get_client") as sign_in, \
             patch.object(account, "get_feed", return_value=SimpleNamespace(feed=samples)) as read:
            response = self.submit("/settings/reposts", intent="preview", uri=feed, limit=2,
                                   include="release, version", exclude="beta")
            sign_in.assert_not_called()
            read.assert_called_once_with(feed)
        self.assertIn(b"First #Release", response.data)
        self.assertEqual(3, response.data.count(b">Matches</span>"))
        self.assertIn(b"Excluded keyword: beta", response.data)
        self.assertIn(b"No included keyword matched", response.data)
        self.assertIn(b'value="release, version"', response.data)
        self.assertNotIn(b"Outside sample", response.data)
        self.assertEqual(previous, db.repost_options())
        self.assertEqual(previous, self.module["worker"].reposts)
        self.assertEqual("0", db.setting("reposting_enabled"))
        self.assertFalse(db.recent_reposts())
        self.assertTrue(db.claim_repost("at://did:plc:owner/app.bsky.feed.post/0", "cid"))

    def test_custom_feed_setup_is_independent_and_requires_valid_configuration(self):
        self.dashboard()
        bot = self.module["worker"]
        self.submit("/settings/toggle-reposting")
        self.assertEqual("0", db.setting("reposting_enabled"))
        self.submit("/settings/reposts", uri="https://example.org/", did="bad")
        self.assertFalse(bot.reposts.uri)
        with patch.object(bot._publisher, "resolve_handle", return_value="did:plc:creator"):
            self.submit("/settings/reposts", uri="https://bsky.app/profile/example.org/feed/key",
                        topic="all", include="Games", limit="3")
        self.assertEqual(bot.reposts, db.repost_options())
        self.assertEqual("at://did:plc:creator/app.bsky.feed.generator/key", bot.reposts.uri)
        self.assertEqual("0", db.setting("reposting_enabled"))
        with patch.object(bot._publisher, "check_repost_account", return_value="did:plc:me"), \
             patch.object(bot._publisher, "get_feed", return_value=SimpleNamespace(feed=[], cursor=None)):
            self.submit("/settings/toggle-reposting")
        self.assertEqual("1", db.setting("reposting_enabled"))
        self.assertEqual("did:plc:me", db.repost_options().account_did)
        self.assertEqual("0", db.setting("autopost_enabled"))
        self.submit("/settings/reposts", uri="at://did:plc:creator/app.bsky.feed.generator/other")
        self.assertTrue(bot.reposts.uri.endswith("/key"))

    def test_offline_draft_edit_schedule_and_cancel(self):
        self.dashboard()
        self.submit("/posts/save", text="Draft text")
        draft = outbox.pending()[0]
        self.assertIn(b"Draft text", self.client.get(f"/?view=compose&draft={draft['id']}").data)
        self.submit("/posts/save", intent="now", text="Do not publish", draft_id=draft["id"])
        self.assertEqual("Draft text", outbox.get_draft(draft["id"])["text"])
        post = dict(draft_id=draft["id"], text="Ready", intent="schedule",
                    when="2099-12-05T10:20", offset_minutes="480")
        account = self.module["publisher"]
        with patch.object(account, "check_connection"), patch.object(account, "account_did", return_value="did:plc:me"):
            self.submit("/posts/save", **post)
            self.submit("/posts/save", **post)
        row, = outbox.pending()
        self.assertEqual("Ready", row["text"])
        self.assertEqual("2099-12-05T18:20:00+00:00", row["scheduled_at"])
        self.assertEqual("did:plc:me", row["account_did"])
        self.assertEqual("scheduled", row["status"])
        self.assertIsNone(outbox.get_draft(row["id"]))
        self.submit(f"/posts/{row['id']}/cancel")
        self.assertEqual("Ready", outbox.get_draft(row["id"])["text"])
        self.submit(f"/posts/{row['id']}/delete")
        self.assertFalse(outbox.pending())

    def test_resubmitting_a_new_post_after_delivery_cannot_send_a_second_copy(self):
        self.dashboard({"BLUESKY_HANDLE": "studio.example", "BLUESKY_APP_PASSWORD": "fake"})
        page = self.client.get("/?view=compose").get_data(as_text=True)
        key = re.search(r'name="submission_key" value="([^"]+)"', page)[1]
        data = dict(intent="now", text="Music night #show", submission_key=key)
        account = self.module["publisher"]
        with patch.object(account, "check_connection"), \
             patch.object(account, "account_did", return_value="did:plc:me"), \
             patch.object(account, "post_original", return_value="at://did:plc:me/app.bsky.feed.post/1") as post:
            self.submit("/posts/save", **data)
            self.module["worker"].publish_scheduled()
            duplicate = self.submit("/posts/save", **data)
            self.assertIn(b"already saved", duplicate.data)
            self.module["worker"].publish_scheduled()
            post.assert_called_once()
            self.assertEqual(1, len(outbox.recent()))
            self.assertFalse(outbox.pending())
            # Reuse of the same words from a new form is intentional.
            next_key = re.search(r'name="submission_key" value="([^"]+)"',
                                 duplicate.get_data(as_text=True))[1]
            self.assertNotEqual(next_key, key)
            self.submit("/posts/save", **dict(data, submission_key=next_key))
            self.assertEqual(1, len(outbox.pending()))
            self.assertEqual(400, self.submit("/posts/save", **dict(data, draft_id="oops")).status_code)

    def test_two_local_installations_do_not_share_a_browser_session_cookie(self):
        first = self.load_app()["app"].config["SESSION_COOKIE_NAME"]
        with tempfile.TemporaryDirectory() as other, patch.object(db, "INSTANCE_DIR", Path(other)):
            second = self.load_app()["app"].config["SESSION_COOKIE_NAME"]
        self.assertNotEqual(first, second)
        self.assertEqual(first, self.load_app()["app"].config["SESSION_COOKIE_NAME"])

    def test_failed_validation_preserves_written_text_but_creates_no_post(self):
        self.dashboard()
        for when in ("", "2020-01-01T09:30", "invalid", "2031-12-40T23:00"):
            response = self.submit("/posts/save", text="Still editing", when=when, intent="schedule")
            self.assertIn(b"Still editing", response.data)
        self.submit("/posts/save", intent="now", text="x" * 301)
        self.assertFalse(outbox.pending())

    def test_default_dashboard_remains_local_and_open(self):
        module = self.load_app()
        self.assertEqual("127.0.0.1", module["APP_HOST"])
        response = module["app"].test_client().get("/")
        self.assertEqual(200, response.status_code)
        self.assertIn(b"<title>Bluesky Automation Tool</title>", response.data)
        self.assertIn(f"v{config.VERSION}".encode(), response.data)
        self.assertIn(b'brand-mark">BAT<', response.data)
        self.assertIn(b"Connect the account", response.data)
        self.assertIn(b"Original posts", response.data)
        self.assertNotIn(b"oninews", response.data.lower())
        client = module["app"].test_client()
        self.assertIn(b"geopolitics filter", client.get("/?view=settings").data)
        reposts = client.get("/?view=reposts")
        self.assertIn(b"Start custom-feed reposting", reposts.data)
        self.assertIn(b"marks current feed items as a baseline", reposts.data)
        self.assertEqual("", module["publisher"].handle)
        self.assertEqual("", module["worker"].reposts.uri)
        self.assertEqual("", module["worker"].reposts.account_did)
        self.assertEqual("0", db.setting("geopolitics_only"))
        self.assertEqual("0", db.setting("autopost_enabled"))
        self.assertEqual("0", db.setting("reposting_enabled"))

    def test_custom_dashboard_name(self):
        module = self.load_app()
        with patch.dict(os.environ, {"BOT_NAME": "World Desk"}):
            response = module["app"].test_client().get("/")
        self.assertIn(b"<title>World Desk</title>", response.data)
        self.assertIn(b'brand-mark">WD<', response.data)

    def test_dashboard_rename_is_local_and_can_fall_back_to_the_environment(self):
        self.dashboard()
        with patch.dict(os.environ, {"BOT_NAME": "Original name"}):
            page = self.submit("/settings/name", name="   Arcade   News ")
            self.assertIn(b"<title>Arcade News</title>", page.data)
            self.assertIn(b'brand-mark">AN<', page.data)
            self.submit("/settings/name", name="x" * 41)
            self.assertEqual("Arcade News", db.setting("dashboard_name"))
            self.assertIn(b"<title>Original name</title>", self.submit("/settings/name", name="").data)
        self.assertFalse(self.module["publisher"].configured)

    def test_reposting_toggle_validates_account_and_persists_opt_in(self):
        module = self.load_app()
        client = module["app"].test_client()
        client.get("/")
        with client.session_transaction() as session:
            csrf_token = session["csrf_token"]

        with patch.object(
            module["worker"], "activate_custom_repost_feed", return_value=3
        ) as baseline:
            response = client.post(
                "/settings/toggle-reposting", data={"csrf_token": csrf_token}
            )
        self.assertEqual(302, response.status_code)
        baseline.assert_called_once_with()
        self.assertEqual("1", db.setting("reposting_enabled"))

        with client.session_transaction() as session:
            csrf_token = session["csrf_token"]
        response = client.post(
            "/settings/toggle-reposting", data={"csrf_token": csrf_token}
        )
        self.assertEqual(302, response.status_code)
        self.assertEqual("0", db.setting("reposting_enabled"))

    def test_reposting_does_not_enable_when_baseline_fails(self):
        module = self.load_app()
        client = module["app"].test_client()
        client.get("/")
        with client.session_transaction() as session:
            csrf_token = session["csrf_token"]
        with patch.object(
            module["worker"], "activate_custom_repost_feed",
            side_effect=RuntimeError("AppView unavailable"),
        ):
            response = client.post(
                "/settings/toggle-reposting", data={"csrf_token": csrf_token}
            )
        self.assertEqual(302, response.status_code)
        self.assertEqual("0", db.setting("reposting_enabled"))
        self.assertIn(b"AppView unavailable", client.get("/").data)

    def test_network_binding_requires_password_or_explicit_override(self):
        for host in ("0.0.0.0", "::", "192.0.2.1"):
            for override in ("", "0", "true"):
                with self.subTest(host=host, override=override):
                    with self.assertRaises(SystemExit) as caught:
                        self.load_app({
                            "APP_HOST": host, "ALLOW_OPEN_DASHBOARD": override,
                        })
                    self.assertEqual(2, caught.exception.code)
        module = self.load_app({
            "APP_HOST": "0.0.0.0", "ALLOW_OPEN_DASHBOARD": "1",
        })
        self.assertEqual(200, module["app"].test_client().get("/").status_code)

    def test_password_protects_dashboard_and_forms_but_not_health(self):
        module = self.load_app({
            "APP_HOST": "0.0.0.0", "DASHBOARD_PASSWORD": "test-password-£",
            "ALLOW_OPEN_DASHBOARD": "1",
        })
        client = module["app"].test_client()
        for path in ("/", "/static/style.css", "/logos/missing.webp"):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(401, response.status_code)
                self.assertIn("Basic", response.headers["WWW-Authenticate"])
        self.assertEqual(401, client.get(
            "/", auth=("any", "wrong-password")
        ).status_code)
        self.assertEqual(200, client.get(
            "/", auth=("any", "test-password-£")
        ).status_code)
        self.assertEqual(401, client.post("/settings/toggle-autopost").status_code)
        self.assertEqual(400, client.post(
            "/settings/toggle-autopost", auth=("any", "test-password-£")
        ).status_code)
        for ok in (True, False):
            state = {"ok": ok}
            with self.subTest(ok=ok), \
                 patch.object(module["worker"], "health", return_value=state):
                response = client.get("/health")
                self.assertEqual(200 if ok else 503, response.status_code)
                self.assertEqual(state, response.json)

    def test_main_honors_host_port_and_exits_cleanly_on_sigterm(self):
        with patch("waitress.create_server") as create, \
             patch("webbrowser.open") as browse, \
             patch("signal.signal") as register_signal:
            module = self.load_app({
                "APP_HOST": "0.0.0.0", "APP_PORT": "5001",
                "ALLOW_OPEN_DASHBOARD": "1",
            }, run_name="__main__")
        create.assert_called_once_with(module["app"], host="0.0.0.0", port=5001)
        create.return_value.run.assert_called_once_with()
        browse.assert_not_called()
        self.assertEqual(signal.SIGTERM, register_signal.call_args.args[0])
        with self.assertRaises(SystemExit) as caught:
            register_signal.call_args.args[1](signal.SIGTERM, None)
        self.assertEqual(0, caught.exception.code)

    def test_open_uses_bound_local_port_when_default_is_in_use(self):
        for error in (errno.EADDRINUSE, 10013):
            with patch("waitress.create_server") as create, \
                 patch("socket.create_server") as bind, patch("webbrowser.open") as browse, \
                 patch("sys.argv", ["app.py", "--open"]), patch("signal.signal"):
                listener = bind.return_value
                listener.getsockname.return_value = ("127.0.0.1", 53222)
                bind.side_effect = [OSError(error, "occupied"), listener]
                module = self.load_app(run_name="__main__")
            self.assertEqual([5000, 0], [call.args[0][1] for call in bind.call_args_list])
            create.assert_called_once_with(module["app"], sockets=[listener])
            browse.assert_called_once_with("http://127.0.0.1:53222")
            create.return_value.run.assert_called_once_with()

    def test_server_binding_error_does_not_open_another_app_or_move_ports(self):
        for env, argv in (({}, ["app.py"]), ({"APP_HOST": "0.0.0.0", "DASHBOARD_PASSWORD": "pw"},
                                           ["app.py", "--open"])):
            with patch("waitress.create_server", side_effect=OSError(errno.EADDRINUSE, "occupied")) as create, \
                 patch("webbrowser.open") as browse, patch("sys.argv", argv), patch("signal.signal"):
                with self.assertRaises(SystemExit) as caught:
                    self.load_app(env, run_name="__main__")
                self.assertEqual(2, caught.exception.code)
                create.assert_called_once()
                browse.assert_not_called()


if __name__ == "__main__":
    unittest.main()
