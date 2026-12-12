"""User-selectable filters and formatting for feed automations."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Callable, Mapping
from urllib.parse import unquote, urlsplit

from atproto_client.models.string_formats import DID_RE, DOMAIN_RE, RKEY_RE

import topics


NEWS_TEMPLATE = "{title}\n\n(Source: {source})\n\n{link}"
DEFAULT_TEMPLATE = "{title}\n\n{source} · {link}"
TEMPLATES = {
    "Simple": DEFAULT_TEMPLATE,
    "Podcast": "🎧 New episode from {source}\n\n{title}\n{link}",
    "Product update": "{source} released {title}\n\n{summary}\n\n{link}",
    "Blog": "On the blog · {source}\n\n{title}\n\n{link}",
    "News": NEWS_TEMPLATE,
}
PLACEHOLDER = re.compile(r"\{(title|source|link|summary)\}")


def validate_template(value: str) -> None:
    if not value or len(value) > 300:
        raise ValueError("Enter a post template up to 300 characters long.")
    remainder = PLACEHOLDER.sub("", value)
    if "{" in remainder or "}" in remainder:
        raise ValueError("Use only {title}, {source}, {link} and optional {summary} in braces.")
    if any(value.count(field) != 1 for field in ("{title}", "{source}", "{link}")):
        raise ValueError("Include {title}, {source} and {link} exactly once each.")
    if value.count("{summary}") > 1:
        raise ValueError("Use {summary} at most once.")


def _terms(value: str) -> list[str]:
    return [term.strip() for term in value.split(",") if term.strip()]


@dataclass(frozen=True)
class Filters:
    topic: str = "default"
    include: str = ""
    exclude: str = ""

    def __post_init__(self):
        if self.topic not in {"default", "all", "geopolitics"}:
            raise ValueError("Choose a valid topic filter.")
        if max(len(self.include), len(self.exclude)) > 500:
            raise ValueError("Keep each keyword list within 500 characters.")

    @classmethod
    def from_form(cls, form: Mapping[str, str]) -> Filters:
        return cls(
            topic=form.get("topic", "default"),
            include=", ".join(_terms(form.get("include", ""))),
            exclude=", ".join(_terms(form.get("exclude", ""))),
        )

    def uses_geopolitics(self, default: bool) -> bool:
        return default if self.topic == "default" else self.topic == "geopolitics"

    def reason(
        self, title: str, default: bool, *, item: dict | None = None,
        keyword_text: str | None = None,
    ) -> str | None:
        """Return why an item would be skipped, or None if it passes.

        RSS already carries the headline-only assessment and sports metadata.
        Reposts use the linked title or first meaningful line for that same test.
        """
        if self.uses_geopolitics(default):
            if item is None:
                accepted, _, reason = topics.assess(title)
                if not accepted:
                    return reason or "not geopolitical"
            elif item.get("sport") or item.get("geopolitical") is False:
                return item.get("topic_reason") or (
                    "sports coverage" if item.get("sport") else "not geopolitical"
                )
        text = (title if keyword_text is None else keyword_text).casefold()
        for term in _terms(self.exclude):
            if term.casefold() in text:
                return f"Excluded keyword: {term}"
        required = _terms(self.include)
        if required and not any(term.casefold() in text for term in required):
            return "No included keyword matched"
        return None


@dataclass(frozen=True)
class FeedOptions:
    filters: Filters = Filters()
    template: str = DEFAULT_TEMPLATE
    card: str = "preview"
    similar: str = "default"

    def __post_init__(self):
        validate_template(self.template)
        if self.card not in {"preview", "logo", "link"}:
            raise ValueError("Choose a valid link preview style.")
        if self.similar not in {"default", "on", "off"}:
            raise ValueError("Choose a valid title matching option.")

    @classmethod
    def from_form(cls, form: Mapping[str, str]) -> FeedOptions:
        return cls(
            filters=Filters.from_form(form),
            template=form.get("template", DEFAULT_TEMPLATE).replace("\r\n", "\n").strip(),
            card=form.get("card", "preview"),
            similar=form.get("similar", "default"),
        )

    def encode(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def decode(cls, data: str | None) -> FeedOptions:
        # A missing options value always denotes a pre-upgrade feed.
        if not data:
            return cls(template=NEWS_TEMPLATE)
        fields = json.loads(data)
        return cls(filters=Filters(**fields.pop("filters")), **fields)


@dataclass(frozen=True)
class RepostOptions:
    uri: str = ""
    account_did: str = ""
    filters: Filters = Filters()
    limit: int = 5  # Maximum new matches per poll. Zero retains the old unlimited behavior.


def clean_handle(value: str) -> str:
    handle = value.strip().removeprefix("@").lower()
    if len(handle) > 253 or not DOMAIN_RE.fullmatch(handle):
        raise ValueError("Enter a full Bluesky handle such as yourname.bsky.social.")
    return handle


def validate_did(value: str) -> str:
    if len(value) > 2048 or not DID_RE.fullmatch(value):
        raise ValueError("Enter a valid account DID, or leave the restriction blank.")
    return value


def feed_uri(value: str, resolve_handle: Callable[[str], str]) -> str:
    """Convert a public Bluesky share link or generator URI to a stable AT URI."""
    value = value.strip()
    error = "Paste a Bluesky feed link or an at:// URI for a feed generator."
    if not value or len(value) > 4096 or any(char.isspace() for char in value):
        raise ValueError(error)
    parsed = urlsplit(value)
    if parsed.scheme == "https" and parsed.netloc.lower() == "bsky.app":
        match = re.fullmatch(r"/profile/([^/]+)/feed/([^/]+)/?", parsed.path)
        if not match:
            raise ValueError(error)
        owner, key = map(unquote, match.groups())
    elif parsed.scheme == "at" and not parsed.query and not parsed.fragment:
        match = re.fullmatch(r"/app\.bsky\.feed\.generator/([^/]+)", parsed.path)
        if not match:
            raise ValueError(error)
        owner, key = parsed.netloc, match.group(1)
    else:
        raise ValueError(error)
    if not RKEY_RE.fullmatch(key) or key in {".", ".."}:
        raise ValueError(error)
    if not owner.startswith("did:"):
        owner = resolve_handle(clean_handle(owner))
    return f"at://{validate_did(owner)}/app.bsky.feed.generator/{key}"
