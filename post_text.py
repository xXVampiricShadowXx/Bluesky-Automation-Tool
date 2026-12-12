"""Build the same text and rich links for the preview and the publisher."""

from __future__ import annotations

from urllib.parse import urlsplit

import regex
from atproto import client_utils

from automation import NEWS_TEMPLATE, PLACEHOLDER, validate_template


MAX_CHARACTERS = 300
MAX_BYTES = 3000
_GRAPHEME = regex.compile(r"\X")
_RICH_TEXT = regex.compile(r"(?i)https?://[^\s<>]+|(?<![\w#])#[\p{L}\p{M}\p{N}_]+")


def character_count(text: str) -> int:
    return len(_GRAPHEME.findall(text))


def validate_text(text: str) -> None:
    if not text.strip():
        raise ValueError("Write something before saving or scheduling a post.")
    if len(text.encode("utf-8")) > MAX_BYTES or character_count(text) > MAX_CHARACTERS:
        raise ValueError(
            "This exceeds Bluesky's post-length limit of 300 characters or 3,000 UTF-8 bytes."
        )


def attribution_line(source_name: str, credit: str | None = None) -> str:
    source_name = source_name.strip()
    credit = (credit or "").strip()
    if credit and credit.casefold() != source_name.casefold():
        return f"Source: {source_name}, with {credit}"
    return f"Source: {source_name}"


def _link_display_text(article_url: str) -> str:
    host = (urlsplit(article_url).hostname or "").lower()
    return host.removeprefix("www.") or article_url


def _rich_text(builder: client_utils.TextBuilder, text: str) -> None:
    """Apply link and hashtag facets to user-written text only."""
    position = 0
    for match in _RICH_TEXT.finditer(text):
        token = match.group()
        if token.startswith("#"):
            if token[1:].isnumeric() or character_count(token[1:]) > 64 or len(token[1:].encode()) > 640:
                continue
            builder.text(text[position:match.start()]).tag(token, token[1:])
        else:
            token = token.rstrip(".,;:!?'\"")
            while token.endswith(")") and token.count(")") > token.count("("):
                token = token[:-1]
            try:
                parsed = urlsplit(token)
                if not parsed.hostname or parsed.username is not None:
                    continue
            except ValueError:
                continue
            builder.text(text[position:match.start()]).link(token, token)
        position = match.start() + len(token)
    builder.text(text[position:])


def original_text(text: str) -> client_utils.TextBuilder:
    validate_text(text)
    builder = client_utils.TextBuilder()
    _rich_text(builder, text)
    return builder


def _fit_summary(summary: str, fixed_text: str) -> str:
    """The optional excerpt can shrink. The title, credit and link never do."""
    available = MAX_CHARACTERS - character_count(fixed_text)
    byte_limit = MAX_BYTES - len(fixed_text.encode())
    parts = _GRAPHEME.findall(summary)
    if len(parts) <= available and len(summary.encode()) <= byte_limit:
        return summary
    if available < 2 or byte_limit < 4:
        return ""
    parts = parts[:available - 1]
    while parts and len("".join(parts).encode()) > byte_limit - 3:
        parts.pop()
    return "".join(parts).rstrip() + "…" if parts else ""


def feed_text(
    headline: str, source_name: str, article_url: str, credit: str | None = None,
    *, template: str = NEWS_TEMPLATE, summary: str = "",
) -> client_utils.TextBuilder:
    validate_template(template)
    fields = {
        "title": headline,
        "source": attribution_line(source_name, credit).removeprefix("Source: "),
        "link": _link_display_text(article_url),
        "summary": "",
    }
    if "{summary}" in template:
        fixed_text = PLACEHOLDER.sub(lambda m: fields[m[1]], template)
        fields["summary"] = _fit_summary(summary, fixed_text)
        if not fields["summary"]:
            template = regex.sub(r"\n{3,}", "\n\n", template.replace("{summary}", "")).strip()
    builder = client_utils.TextBuilder()
    position = 0
    for match in PLACEHOLDER.finditer(template):
        _rich_text(builder, template[position:match.start()])
        if match[1] == "link":
            builder.link(fields["link"], article_url)
        else:
            builder.text(fields[match[1]])
        position = match.end()
    _rich_text(builder, template[position:])
    validate_text(builder.build_text())
    return builder
