"""RSS and Atom fetching, normalization, and optional news metadata."""

from __future__ import annotations

import calendar
import gzip
import html
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from io import BytesIO

import feedparser

from config import USER_AGENT
from netsafe import _public_url_opener
from topics import assess


TIMEOUT_SECONDS = 25
MAX_FEED_BYTES = 4_000_000


@dataclass
class FeedSnapshot:
    title: str
    website_url: str
    entries: list[dict]
    etag: str | None
    last_modified: str | None
    not_modified: bool = False
    alternatives: dict[str, str] = field(default_factory=dict)


def _validate_url(url: str) -> str:
    clean = url.strip()
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Feed URL must start with http:// or https://.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Feed URLs cannot contain credentials.")
    return clean


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    value = re.sub(r"<[^>]*>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def _published(entry) -> str | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    try:
        stamp = calendar.timegm(parsed)
        return datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return None


def _byline(entry) -> str:
    authors = entry.get("authors") or []
    names = [str(author.get("name", "")) for author in authors]
    names = [name for name in names if name.strip()]
    return _clean_text(" ; ".join(names) or entry.get("author") or entry.get("dc_creator"))


_WIRE_CREDITS = (
    (re.compile(r"\bAustralian\s+Associated\s+Press\b", re.I), "AAP"),
    (re.compile(r"\bAAP\b", re.I), "AAP"),
    (re.compile(r"\b(?:The\s+)?Canadian\s+Press\b", re.I), "The Canadian Press"),
    (re.compile(r"\bAssociated\s+Press\b", re.I), "Associated Press"),
    (re.compile(r"\bReuters\b", re.I), "Reuters"),
    (re.compile(r"\bAFP\b", re.I), "AFP"),
    (re.compile(r"\bAgence France[- ]Presse\b", re.I), "AFP"),
    (re.compile(r"\bAP\b", re.I), "Associated Press"),
)


def wire_credit(byline: str | None) -> str | None:
    """Return the recognized wire agencies in a feed byline, if any."""
    if not byline:
        return None
    matches = []
    for pattern, name in _WIRE_CREDITS:
        matches.extend((match.start(), match.end(), name) for match in pattern.finditer(byline))
    matches.sort(key=lambda match: (match[0], -(match[1] - match[0])))
    selected = []
    for match in matches:
        if any(match[0] >= start and match[1] <= end for start, end, _ in selected):
            continue
        selected.append(match)
    credits = list(dict.fromkeys(name for _, _, name in sorted(selected)))
    if not credits:
        return None
    return " and ".join(credits)


def is_sport(entry: dict, url: str) -> bool:
    """Identify sports coverage from an exact feed category or URL path segment."""
    for tag in entry.get("tags", []):
        term = str(tag.get("term", "")).strip()
        if re.search(r"\bsports?\b", term, re.I):
            return True
    segments = {
        segment.casefold()
        for segment in urllib.parse.urlsplit(url).path.split("/")
        if segment
    }
    return bool(segments & {"sport", "sports", "football"})


def _article_url(link: str, base_url: str) -> str:
    if not link or not link.strip():
        return ""
    try:
        joined = urllib.parse.urljoin(base_url, link.strip())
        parsed = urllib.parse.urlsplit(joined)
        _ = parsed.port  # Reject out-of-range or non-numeric ports.
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
        return ""
    # Fragments do not identify a distinct article. Keep query parameters intact.
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))


class _FeedLinks(HTMLParser):
    """Read only RSS/Atom links a website explicitly advertises in its head."""

    def __init__(self, url: str) -> None:
        super().__init__()
        self.base = url
        self.links: dict[str, str] = {}
        self.done = False

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self.done = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body":
            self.done = True
        if self.done or tag not in {"link", "base"} or len(self.links) >= 20:
            return
        fields = {k: v.strip() for k, v in attrs if v}
        target = _article_url(fields.get("href", ""), self.base)
        if not target or len(target) > 4096:
            return
        if tag == "base":
            self.base = target
            return
        kind = fields.get("type", "").split(";")[0].strip().lower()
        if ("alternate" in fields.get("rel", "").lower().split()
                and kind in {"application/rss+xml", "application/atom+xml"}):
            label = "Atom" if kind == "application/atom+xml" else "RSS"
            self.links.setdefault(target, _clean_text(fields.get("title"))[:120] or label)


def _entry_link(entry, base: str) -> str:
    """Prefer an episode page or permalink to a direct media file."""
    link = _article_url(entry.get("link", ""), base)
    if link:
        return link
    guid = str(entry.get("id") or entry.get("guid") or "")
    if guid.lower().startswith(("https://", "http://")):
        link = _article_url(guid, base)
        if link:
            return link
    for enclosure in entry.get("enclosures", []):
        if (enclosure.get("type") or "").lower().startswith(("audio/", "video/")):
            link = _article_url(enclosure.get("href", ""), base)
            if link:
                return link
    return ""


def _entry_summary(entry) -> str:
    excerpt = entry.get("summary")
    if not excerpt:
        excerpt = next((
            part.get("value") for part in entry.get("content", [])
            if part.get("type", "") in {"text/plain", "text/html", "application/xhtml+xml"}
            and part.get("value")
        ), "")
    return _clean_text(excerpt)[:3000]


_TRACKING_QUERY_KEYS = {
    "dclid",
    "fbclid",
    "gbraid",
    "gclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "mkt_tok",
    "wbraid",
}


def canonical_story_key(url: str) -> str:
    """Normalize article URLs for global duplicate detection, without changing post links."""
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return url.strip()

    hostname = parsed.hostname.lower()
    if hostname.startswith("www."):
        hostname = hostname[4:]
    site = hostname
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    try:
        port = parsed.port
    except ValueError:
        return url.strip()
    default_port = 80 if parsed.scheme.lower() == "http" else 443
    if port and port != default_port:
        hostname = f"{hostname}:{port}"

    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"
    query = parsed.query
    if site == "dw.com" or site.endswith(".dw.com"):
        match = re.search(r"/(a-\d+)(?:/|$)", path, re.I)
        if match:
            path, query = f"/{match.group(1).lower()}", ""
    elif site == "abc.net.au" or site.endswith(".abc.net.au"):
        match = re.search(r"/news/(?:.*?/)?(\d{8,})(?:/|$)", path, re.I)
        if match:
            path, query = f"/news/{match.group(1)}", ""
    elif site == "rte.ie" or site.endswith(".rte.ie"):
        match = re.search(r"/(\d+)-[^/]+$", path)
        if match:
            path = f"{path[:match.start()]}/{match.group(1)}"
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if not query:
        query_pairs = []
    else:
        query_pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    query_pairs = [
        (key, value)
        for key, value in query_pairs
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_QUERY_KEYS
        and not (hostname == "dw.com" and key.lower() == "maca")
    ]
    query_pairs.sort(key=lambda pair: (pair[0].casefold(), pair[1]))
    query = urllib.parse.urlencode(query_pairs, doseq=True)

    # Scheme, www, fragments, trailing slashes, query order, and common tracking
    # parameters do not make a distinct story for this bot's duplicate guard.
    return urllib.parse.urlunsplit(("https", hostname, path, query, ""))


def fetch_snapshot(
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    discover: bool = False,
) -> FeedSnapshot:
    url = _validate_url(url)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml, */*;q=0.8",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    request = urllib.request.Request(url, headers=headers)

    try:
        with _public_url_opener().open(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_FEED_BYTES + 1)
            if len(raw) > MAX_FEED_BYTES:
                raise ValueError("Feed is larger than 4 MB; refusing to load it.")
            if raw.startswith(b"\x1f\x8b"):
                try:
                    with gzip.GzipFile(fileobj=BytesIO(raw)) as compressed:
                        raw = compressed.read(MAX_FEED_BYTES + 1)
                except (EOFError, OSError, zlib.error) as exc:
                    raise ValueError("Could not fetch feed: invalid gzip data.") from exc
                if len(raw) > MAX_FEED_BYTES:
                    raise ValueError("Feed is larger than 4 MB; refusing to load it.")
            response_url = response.geturl()
            response_etag = response.headers.get("ETag") or etag
            response_modified = response.headers.get("Last-Modified") or last_modified
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return FeedSnapshot("", "", [], etag, last_modified, not_modified=True)
        raise ValueError(f"Feed server returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError, EOFError, zlib.error) as exc:
        raise ValueError(f"Could not fetch feed: {exc}") from exc

    parsed = feedparser.parse(raw)
    # Discovery is for onboarding only. Pollers always use the selected feed,
    # and never change an existing subscription based on a page's HTML.
    if discover and not parsed.entries:
        parser = _FeedLinks(response_url)
        parser.feed(raw[:262144].decode("utf-8", errors="replace"))
        parser.links.pop(response_url, None)
        parser.links.pop(url, None)
        if parser.links:
            return FeedSnapshot("", response_url, [], None, None, alternatives=parser.links)
        if re.search(br"<(?:!doctype\s+html|html)\b", raw[:1024], re.I):
            raise ValueError("This page does not advertise a feed. Paste its RSS or Atom URL.")
    if parsed.bozo and not parsed.entries:
        detail = str(parsed.bozo_exception or "invalid XML")
        raise ValueError(f"Feed could not be parsed: {detail[:180]}")

    feed_title = _clean_text(parsed.feed.get("title"))
    website_url = _article_url(parsed.feed.get("link", ""), response_url)
    entries: list[dict] = []
    for index, entry in enumerate(parsed.entries):
        headline = _clean_text(entry.get("title"))
        article_link = _entry_link(entry, response_url)
        if not headline or not article_link:
            continue
        sport = is_sport(entry, article_link)
        geopolitical, _score, topic_reason = assess(headline)
        if sport:
            geopolitical = False
            topic_reason = "sport"
        entries.append(
            {
                # Use a normalized key for deduplication, but preserve the original
                # article URL for the clickable link in the post.
                "key": canonical_story_key(article_link),
                "headline": headline[:1000],
                "summary": _entry_summary(entry),
                "url": article_link,
                "published_at": _published(entry),
                "credit": wire_credit(_byline(entry)),
                "sport": sport,
                "geopolitical": geopolitical,
                "topic_reason": topic_reason,
                "_order": index,
            }
        )

    # If feed timestamps exist, publish a burst of new items oldest-first.
    entries.sort(key=lambda item: (item["published_at"] or "", item["_order"]))
    for entry in entries:
        entry.pop("_order", None)

    return FeedSnapshot(
        title=feed_title,
        website_url=website_url,
        entries=entries,
        etag=response_etag,
        last_modified=response_modified,
    )
