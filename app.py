"""Local dashboard for Bluesky Automation Tool."""

from __future__ import annotations

import atexit
import errno
import hashlib
import hmac
import os
import re
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from waitress import create_server
from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
EXTERNAL_ACCOUNT = any(os.getenv(k) for k in ("BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD"))
load_dotenv(ENV_FILE)

import automation
import config
import db
import logos
import outbox
import starter
from feeds import fetch_snapshot
from post_text import character_count, feed_text, validate_text
from publisher import BlueskyPublisher
from worker import BotWorker


APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")
REPOST_URI_OVERRIDE = os.getenv("BLUESKY_REPOST_FEED_URI", "").strip()
REPOST_DID_OVERRIDE = os.getenv("BLUESKY_REPOST_ACCOUNT_DID", "").strip()
if (
    APP_HOST not in LOCAL_HOSTS
    and not DASHBOARD_PASSWORD
    and os.getenv("ALLOW_OPEN_DASHBOARD") != "1"
):
    print("Set DASHBOARD_PASSWORD before listening on the network.", file=sys.stderr)
    sys.exit(2)


def _pid_is_running(pid: int) -> bool:
    """Check for an existing instance without signaling a Windows process."""
    if not 0 < pid < 2**31:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return True
        except ProcessLookupError:
            return False
        return True
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return f'"{pid}"' in result.stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        # If the check itself fails for some reason, don't block startup over it.
        return False


def _ensure_single_instance() -> None:
    """Refuse to start if another copy of this app is already running.

    Without this, a second (or third...) copy launched while an earlier one was
    still alive - e.g. from restarting start.ps1 after it looked like it had
    failed - would each run their own independent posting loop against the same
    Bluesky account, all at once.
    """
    try:
        lock = db.acquire_worker_lock()
    except (PermissionError, BlockingIOError):
        print("Another copy is already using this data folder, or it is read-only.", file=sys.stderr)
        sys.exit(10)
    atexit.register(lock.close)
    # Check older versions that only wrote a PID, too.
    lock_path = db.INSTANCE_DIR / "bot.pid"
    if lock_path.is_file():
        try:
            old_pid = int(lock_path.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            old_pid = None
        if old_pid and old_pid != os.getpid() and _pid_is_running(old_pid):
            print(f"This dashboard is already running (process ID {old_pid}).", file=sys.stderr)
            sys.exit(10)
    lock_path.write_text(str(os.getpid()), encoding="utf-8")


_ensure_single_instance()
db.init_db()


def _ensure_dashboard_secret() -> str:
    """Reuse a configured DASHBOARD_SECRET, or generate one for this run.

    Set DASHBOARD_SECRET in the process environment to keep sessions valid
    across restarts. Otherwise, sessions are invalidated when the app restarts.
    """
    existing = os.getenv("DASHBOARD_SECRET")
    if existing:
        return existing
    return secrets.token_urlsafe(32)


app = Flask(__name__)
app.secret_key = _ensure_dashboard_secret()
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
# Cookies are scoped to a host, not a port. Give each local data folder
# its own session so a test installation won't invalidate an existing form.
app.config["SESSION_COOKIE_NAME"] = "bat_" + hashlib.sha256(str(db.INSTANCE_DIR).encode()).hexdigest()[:16]
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["ACCOUNT_FILE"] = ENV_FILE
account_lock = threading.Lock()
publisher = BlueskyPublisher()
worker = BotWorker(publisher, db.repost_options())


def csrf_value() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.before_request
def protect_dashboard():
    if request.endpoint == "health" or not DASHBOARD_PASSWORD:
        return None
    auth = request.authorization
    if (
        auth
        and auth.type == "basic"
        and auth.password is not None
        and hmac.compare_digest(
            auth.password.encode("utf-8"), DASHBOARD_PASSWORD.encode("utf-8")
        )
    ):
        return None
    return Response(
        "Dashboard password required.", 401,
        {"WWW-Authenticate": 'Basic realm="Dashboard"'},
    )


@app.before_request
def protect_local_forms() -> None:
    if request.method == "POST":
        expected = session.get("csrf_token", "")
        supplied = request.form.get("csrf_token", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            abort(400, "Form expired. Reload the page and try again.")


@app.context_processor
def inject_template_helpers() -> dict:
    return {"csrf_token": csrf_value}


def _go(view: str, **params):
    return redirect(url_for("index", view=view, **params))


def _can_connect() -> bool:
    """Only offer first-run credential entry on the local machine."""
    return (
        APP_HOST in LOCAL_HOSTS
        and request.remote_addr in {"127.0.0.1", "::1"}
        and urlsplit(request.host_url).hostname in LOCAL_HOSTS
        and not EXTERNAL_ACCOUNT
        and not publisher.app_password
        and db.setting("autopost_enabled") != "1"
        and db.setting("reposting_enabled") != "1"
    )


def _preview(feed, options: automation.FeedOptions) -> dict:
    sample = db.feed_preview(feed)
    if not sample:
        return {"error": "There is no sample yet. A preview will appear after a successful check."}
    headline = sample["headline"]
    reason = options.filters.reason(
        headline, db.setting("geopolitics_only") == "1",
        item=sample if "geopolitical" in sample else None,
    )
    try:
        builder = feed_text(
            headline, feed["source_name"], sample["url"], sample.get("credit"),
            template=options.template, summary=sample.get("summary") or "",
        )
        text = builder.build_text()
    except ValueError as exc:
        return {"error": str(exc), "reason": reason, "title": headline}
    return {
        "text": text, "count": character_count(text), "reason": reason,
        "title": headline, "url": sample["url"], "card": options.card,
    }


@app.get("/health")
def health():
    state = worker.health()
    return state, 200 if state["ok"] else 503


@app.get("/")
def index():
    return _dashboard(request.args.get("view", "overview"))


def _dashboard(view: str, **context):
    if view not in {"overview", "compose", "feeds", "reposts", "settings"}:
        abort(404)
    if view == "feeds":
        context.update(
            sources=db.list_sources(), feeds=db.list_feeds(),
            starters=starter.load_starter_sources(), decode_options=automation.FeedOptions.decode,
            feed_preview=db.feed_preview,
        )
        profile_id = request.args.get("profile", type=int)
        if profile_id is not None:
            context["profile"] = db.get_source(profile_id)
            if not context["profile"]:
                flash("Source not found.", "error")
                return _go("feeds")
        if "edit" not in context and request.args.get("edit", type=int):
            feed = db.get_feed(request.args["edit"])
            if feed is None:
                flash("Feed not found.", "error")
                return _go("feeds")
            options = automation.FeedOptions.decode(feed["options"])
            context.update(edit=feed, options=options, preview=_preview(feed, options))
    elif view == "compose":
        context.update(pending=outbox.pending(), history=outbox.recent(),
                       submission_key=secrets.token_urlsafe(18))
        if "draft_id" not in context and request.args.get("draft", type=int):
            draft = outbox.get_draft(request.args["draft"])
            if not draft:
                flash("This draft is no longer available.", "error")
                return _go("compose")
            context.update(draft_id=draft["id"], compose_text=draft["text"])
    elif view == "reposts":
        context.update(
            uri_override=REPOST_URI_OVERRIDE,
            did_override=REPOST_DID_OVERRIDE,
            expected_did=db.setting("repost_account_did"),
            pinned_did=db.setting("repost_pin"),
            ap_world_feed=config.AP_WORLD_FEED,
            repost_history=db.recent_reposts(),
        )
    elif view == "overview":
        context.update(events=db.list_events(), recent_posts=db.recent_posts())
    dashboard_name = db.setting("dashboard_name")
    name = dashboard_name or config.bot_name()
    return render_template(
        "index.html", view=view, counts=db.counts(),
        bot_name=name, bot_initials=config.bot_initials(name), version=config.VERSION,
        dashboard_name=dashboard_name, default_name=config.bot_name(), project_url=config.REPO_URL,
        geopolitics_only=db.setting("geopolitics_only") == "1",
        match_titles=db.setting("match_titles") == "1",
        templates=automation.TEMPLATES,
        default_template=db.setting("default_template"),
        post_language=db.setting("post_language"),
        bluesky_handle=publisher.handle, bluesky_configured=publisher.configured,
        can_connect=_can_connect(),
        autopost_enabled=db.setting("autopost_enabled") == "1",
        reposting_enabled=db.setting("reposting_enabled") == "1",
        reposts=worker.reposts, **context,
    )


@app.post("/settings/connect")
def connect_account():
    with account_lock:
        if not _can_connect():
            abort(403)
        try:
            handle = automation.clean_handle(request.form.get("handle", ""))
            password = request.form.get("app_password", "").strip()
            if not re.fullmatch(r"[a-zA-Z0-9]{4}(?:-[a-zA-Z0-9]{4}){3}", password):
                raise ValueError("Use a Bluesky app password with four groups of four characters.")
        except ValueError as exc:
            flash(str(exc), "error")
            return _go("overview")
        candidate = BlueskyPublisher(handle, password)
        try:
            candidate.check_connection()
        except Exception:
            flash("Could not connect. Check your handle, app password and internet connection.", "error")
            return _go("overview")
        try:
            config.save_first_account(app.config["ACCOUNT_FILE"], handle, password)
            publisher.use_verified_account(candidate)
            flash(f"Connected @{handle}. You can now choose what to publish.", "success")
        except (OSError, ValueError):
            flash("Could not update .env. Check for existing credentials and file permissions.", "error")
    return _go("overview")


@app.post("/settings/test-bluesky")
def test_bluesky():
    try:
        connected_as = publisher.check_connection()
        flash(f"Bluesky connection works for @{connected_as}.", "success")
    except Exception:
        flash("Connection failed. Check your handle, app password and internet connection.", "error")
    return _go("settings")


@app.post("/settings/defaults")
def save_defaults():
    template = request.form.get("default_template", "").replace("\r\n", "\n")
    language = request.form.get("language", "").strip()
    if template not in automation.TEMPLATES.values():
        flash("Choose a default format for new feeds.", "error")
    elif language and not re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{1,8}){0,3}", language):
        flash("Enter a language code such as en or pt-BR, or leave it blank.", "error")
    else:
        db.set_settings({
            "geopolitics_only": "1" if request.form.get("geopolitics_only") == "1" else "0",
            "match_titles": "1" if request.form.get("match_titles") == "1" else "0",
            "default_template": template, "post_language": language,
        })
        db.add_event("info", "Updated automation defaults.")
        flash("Defaults saved. Previously queued posts are unchanged.", "success")
    return _go("settings")


@app.post("/settings/name")
def save_name():
    name = " ".join(request.form.get("name", "").split())
    if len(name) > 40:
        flash("Keep the dashboard name within 40 characters.", "error")
    else:
        db.set_setting("dashboard_name", name)
        flash("Dashboard name saved.", "success")
    return _go("settings")


@app.post("/sources/add")
@app.post("/sources/<int:source_id>/edit")
def add_source(source_id: int | None = None):
    name = " ".join(request.form.get("name", "").split())
    logo_alt = " ".join(request.form.get("logo_alt", "").split())
    filename = None
    remove_logo = request.form.get("remove_logo") == "1"
    old_file = None
    try:
        if not name or len(name) > 80:
            raise ValueError("Enter a source name up to 80 characters long.")
        if len(logo_alt) > 300:
            raise ValueError("Logo alt text must be 300 characters or shorter.")
        upload = request.files.get("logo")
        if upload and upload.filename:
            if remove_logo:
                raise ValueError("Choose either a replacement logo or Remove logo.")
            filename, default_alt = logos.store_logo_bytes(upload.read(), name)
            logo_alt = logo_alt or default_alt
        elif remove_logo:
            filename, logo_alt = "", ""
        if source_id is None:
            db.add_source(name, filename or "", logo_alt)
        else:
            old_file = db.update_source(source_id, name, filename, logo_alt or f"{name} logo")
    except (ValueError, OSError, sqlite3.Error) as exc:
        if filename:
            (db.LOGO_DIR / filename).unlink(missing_ok=True)
        flash(str(exc), "error")
        return _go("feeds", profile=source_id, _anchor="source-profile")
    else:
        if old_file:
            (db.LOGO_DIR / old_file).unlink(missing_ok=True)
        if source_id is None:
            db.add_event("info", f"Added source profile: {name}.")
            flash(f"Added {name}. Choose it when connecting a feed.", "success")
        else:
            db.add_event("info", f"Updated source profile: {name}.")
            flash(f"Updated {name} across its feeds.", "success")
    return _go("feeds", _anchor="source-profile")


@app.post("/sources/<int:source_id>/delete")
def remove_source(source_id: int):
    source = db.get_source(source_id)
    filename = db.delete_source(source_id)
    if filename is not None:
        if filename:
            (db.LOGO_DIR / filename).unlink(missing_ok=True)
        db.add_event("info", f"Removed source profile: {source['name'] if source else source_id}.")
        flash("Source and its connected feeds were removed.", "success")
    else:
        flash("Source not found.", "error")
    return _go("feeds")


@app.post("/feeds/add")
def add_feed():
    source_id_raw = request.form.get("source_id", "")
    feed_url = request.form.get("url", "").strip()
    name = " ".join(request.form.get("name", "").split())
    try:
        source_id = None
        if source_id_raw:
            source = db.get_source(source_id_raw)
            if not source:
                raise ValueError("Choose an existing source or create a new one.")
            source_id, name = source["id"], source["name"]
        if len(name) > 80:
            raise ValueError("Keep the source name within 80 characters.")
        if len(feed_url) > 4096:
            raise ValueError("Feed URLs can be up to 4,096 characters long.")
        snapshot = fetch_snapshot(feed_url, discover=request.form.get("choice") != "1")
        if len(snapshot.alternatives) > 1:
            return _dashboard(
                "feeds", feed_choices=snapshot.alternatives,
                submitted_name=name, submitted_source=source_id,
            )
        if snapshot.alternatives:
            feed_url = next(iter(snapshot.alternatives))
            # Do one direct check, using the same public-address guard as
            # manual URLs. Never recursively follow feed discovery links.
            snapshot = fetch_snapshot(feed_url)
        if not snapshot.entries:
            raise ValueError("This feed has no entries with both a title and a link.")
        name = name or (snapshot.title or urlsplit(feed_url).hostname or "")[:80]
        feed_id = db.add_feed(
            source_id, feed_url, new_source=name, sample=snapshot.entries,
            etag=snapshot.etag, last_modified=snapshot.last_modified,
        )
    except sqlite3.IntegrityError:
        flash("That feed is already connected. Check your feeds below.", "error")
    except Exception as exc:
        flash(f"Could not add feed: {exc}", "error")
    else:
        db.add_event("info", f"Added a feed for {name}.")
        flash(f"Added {name} paused. Review the sample before enabling this feed.", "success")
        return _go("feeds", edit=feed_id)
    return _go("feeds")


@app.post("/feeds/<int:feed_id>/settings")
def edit_feed(feed_id: int):
    feed = db.get_feed(feed_id)
    if not feed:
        abort(404)
    intent = request.form.get("intent", "preview")
    if intent not in {"live", "preview", "save"}:
        abort(400)
    try:
        options = automation.FeedOptions.from_form(request.form)
    except ValueError as exc:
        if intent == "live":
            return {"error": str(exc)}
        # Redisplay the entered values so a typo doesn't erase template work.
        fields = {key: request.form.get(key, "") for key in ("template", "card", "similar")}
        fields["filters"] = {key: request.form.get(key, "") for key in ("topic", "include", "exclude")}
        return _dashboard("feeds", edit=feed, options=fields, preview={"error": str(exc)}, unsaved=True)
    if intent == "live":
        return _preview(feed, options)
    if intent == "preview":
        return _dashboard("feeds", edit=feed, options=options, preview=_preview(feed, options),
                          unsaved=options != automation.FeedOptions.decode(feed["options"]))
    db.update_feed_options(feed_id, options)
    db.add_event("info", f"Updated posting rules for {feed['source_name']}.")
    flash("Saved feed settings. Changes apply to new items.", "success")
    return _go("feeds", edit=feed_id)


def _change_requested(enabled: bool) -> bool:
    """A second Pause from an older tab must never start posting again."""
    desired = request.form.get("enabled")
    if desired is None:  # Support the original toggle-only forms.
        return True
    if desired not in {"0", "1"}:
        abort(400)
    return enabled != (desired == "1")


@app.post("/feeds/<int:feed_id>/toggle")
def toggle_feed(feed_id: int):
    feed = db.get_feed(feed_id)
    if not feed:
        flash("Feed not found.", "error")
    elif not _change_requested(bool(feed["enabled"])):
        return _go("feeds")
    elif feed["enabled"]:
        db.disable_feed(feed_id)
        db.add_event("info", f"Paused the {feed['source_name']} feed.")
        flash(f"Paused {feed['source_name']} feed.", "success")
    else:
        try:
            worker.activate_feed(feed_id)
            flash(f"Monitoring {feed['source_name']}. Existing items were skipped.", "success")
        except Exception as exc:
            flash(f"Could not enable feed: {exc}", "error")
    return _go("feeds")


@app.post("/feeds/<int:feed_id>/delete")
def remove_feed(feed_id: int):
    feed = db.get_feed(feed_id)
    db.delete_feed(feed_id)
    if feed:
        db.add_event("info", f"Removed the {feed['source_name']} feed.")
        flash("Feed removed.", "success")
    else:
        flash("Feed not found.", "error")
    return _go("feeds")


@app.post("/settings/toggle-autopost")
def toggle_autopost():
    enabled = db.setting("autopost_enabled") == "1"
    if not _change_requested(enabled):
        return _go("feeds")
    if enabled:
        db.pause_autopost()
        db.add_event("info", "RSS and Atom posting was paused.")
        flash("Feed posting paused. Items found while paused will be skipped.", "success")
    else:
        try:
            connected_as = publisher.check_connection()
            db.set_setting("autopost_enabled", "1")
            db.add_event("info", f"Feed posting started for @{connected_as}.")
            flash(f"Automatic feed posting is on for @{connected_as}.", "success")
        except Exception as exc:
            flash(f"Could not start automatic posting: {exc}", "error")
    return _go("feeds")


@app.post("/settings/reposts")
def save_reposts():
    intent = request.form.get("intent", "save")
    if intent not in {"save", "preview"}:
        abort(400)
    try:
        uri = automation.feed_uri(
            REPOST_URI_OVERRIDE or request.form.get("uri", ""),
            publisher.resolve_handle,
        )
        did = REPOST_DID_OVERRIDE or request.form.get("did", "").strip()
        if did:
            automation.validate_did(did)
        limit = request.form.get("limit", "5")
        if not re.fullmatch(r"\d{1,3}", limit) or int(limit) > 100:
            raise ValueError("Choose a limit between 1 and 100, or 0 for all pages.")
        options = automation.RepostOptions(
            uri=uri, account_did=did, filters=automation.Filters.from_form(request.form),
            limit=int(limit),
        )
        if intent == "preview":
            samples = worker.preview_reposts(options)
            return _dashboard("reposts", repost_draft=options, repost_sample=samples)
        worker.save_reposts(options)
        flash("Saved the custom feed. Start reposting when you’re ready.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        flash("Could not look up that feed. Check the link or use its at:// URI.", "error")
    return _go("reposts")


@app.post("/settings/toggle-reposting")
def toggle_reposting():
    enable = db.setting("reposting_enabled") != "1"
    if not _change_requested(not enable):
        return _go("reposts")
    try:
        worker.set_reposting(enable)
        if enable:
            db.add_event("info", f"Custom-feed reposting started for @{publisher.handle}.")
            flash(f"Reposting is on for @{publisher.handle}. Existing items were skipped.", "success")
        else:
            db.add_event("info", "Custom-feed reposting was paused.")
            flash("Custom-feed reposting is paused.", "success")
    except Exception as exc:
        flash(f"Could not start custom-feed reposting: {exc}", "error")
    return _go("reposts")


@app.post("/posts/save")
def save_post():
    intent = request.form.get("intent", "draft")
    text = request.form.get("text", "").replace("\r\n", "\n").strip()
    when = request.form.get("when", "")
    draft_id = request.form.get("draft_id", type=int)
    submission_key = request.form.get("submission_key")
    if submission_key is not None and not re.fullmatch(r"[a-zA-Z0-9_-]{24}", submission_key):
        abort(400)
    if "draft_id" in request.form and (draft_id is None or draft_id < 1):
        abort(400)
    if intent not in {"draft", "schedule", "now"}:
        abort(400)
    try:
        validate_text(text)
        due, did = None, None
        if intent != "draft":
            due = db.utc_now() if intent == "now" else outbox.scheduled_time(
                when, request.form.get("offset_minutes", "0"),
            )
            publisher.check_connection()
            did = publisher.account_did()
        post_id = outbox.save(
            text, draft_id=draft_id, scheduled_at=due, account_did=did,
            language=db.setting("post_language"), submission_key=submission_key,
        )
    except (ValueError, RuntimeError) as exc:
        flash(str(exc), "error")
        return _dashboard("compose", compose_text=text, compose_when=when, draft_id=draft_id)
    except Exception:
        flash("Could not save this post. Check the account connection and try again.", "error")
        return _dashboard("compose", compose_text=text, compose_when=when, draft_id=draft_id)
    if post_id is None:
        flash("This post was already saved. Check your queue and recent posts.", "info")
    elif intent == "draft":
        flash("Draft saved on this device.", "success")
    else:
        db.add_event("info", f"Queued original post #{post_id} for @{publisher.handle}.")
        flash("Queued for the next check." if intent == "now" else "Post scheduled.", "success")
    return _go("compose")


@app.post("/posts/<int:post_id>/cancel")
def cancel_post(post_id: int):
    if outbox.cancel(post_id):
        flash("Removed from the queue and saved as a draft.", "success")
    else:
        flash("This post is no longer waiting in the queue.", "error")
    return _go("compose")


@app.post("/posts/<int:post_id>/delete")
def delete_draft(post_id: int):
    if outbox.delete_draft(post_id):
        flash("Draft removed.", "success")
    else:
        flash("Draft not found.", "error")
    return _go("compose")


@app.get("/logos/<path:filename>")
def logo_file(filename: str):
    return send_from_directory(db.LOGO_DIR, filename, max_age=3600)


@app.errorhandler(413)
def too_large(_error):
    flash("Upload is too large. Logo files must be 10 MB or smaller.", "error")
    return redirect(url_for("index"))


def run_dashboard(*, open_browser: bool = False) -> None:
    try:
        port = int(os.getenv("APP_PORT", "5000"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print("Set APP_PORT to a number from 1 to 65535.", file=sys.stderr)
        sys.exit(2)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    local = APP_HOST in LOCAL_HOSTS
    host = "127.0.0.1" if APP_HOST == "localhost" else APP_HOST
    try:
        if open_browser and local:
            # Bind before starting any workers or opening the browser. Do not
            # share an occupied port via Windows' SO_REUSEADDR behavior.
            family = socket.AF_INET6 if host == "::1" else socket.AF_INET
            try:
                listener = socket.create_server((host, port), family=family)
            except OSError as exc:
                # Windows can report an exclusive/reserved port as WSAEACCES.
                if exc.errno not in {errno.EADDRINUSE, errno.EACCES, 10013, 10048}:
                    raise
                listener = socket.create_server((host, 0), family=family)
            port = listener.getsockname()[1]
            server = create_server(app, sockets=[listener])
        else:
            server = create_server(app, host=host, port=port)
    except OSError as exc:
        print(f"Cannot listen on {host} port {port}. Check APP_HOST and APP_PORT. {exc}", file=sys.stderr)
        sys.exit(2)
    display_host = f"[{host}]" if ":" in host else host
    url = f"http://{display_host}:{port}"
    print(f"{db.setting('dashboard_name') or config.bot_name()} dashboard: {url}", flush=True)
    print("Keep this window open while the app is running.")
    worker.start()
    if open_browser and local:
        try:
            webbrowser.open(url)
        except (webbrowser.Error, OSError):
            print("Open the dashboard address above in your browser.")
    server.run()


if __name__ == "__main__":
    run_dashboard(open_browser="--open" in sys.argv[1:])
else:
    # Preserve support for serving app:app through a single-process WSGI host.
    worker.start()
