import gzip
import io
import unittest
from unittest.mock import MagicMock, patch

import feeds
import netsafe

RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>UN News</title><link>https://news.un.org/en/</link>
<item><title>Security Council meets on Sudan ceasefire</title>
<link>https://news.un.org/en/story/2026/10/1</link>
<dc:creator>Jane Doe, Associated Press</dc:creator></item>
</channel></rss>"""


class FakeResponse(io.BytesIO):
    headers: dict = {}

    def geturl(self):
        return "https://news.un.org/feed/subscribe/en/news/all/rss.xml"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetchTests(unittest.TestCase):
    def test_website_discovery_resolves_public_alternate_urls_only_on_request(self):
        page = b"""<!doctype html><html><head><base href="https://example.org/blog/">
          <link rel="alternate" type="application/rss+xml" title="Updates" href="rss.xml">
          <link rel="ALTERNATE" type="application/atom+xml; charset=utf-8" href="/atom">
          <link rel="alternate" type="application/rss+xml" href="rss.xml#again">
          <link rel="alternate" type="text/html" href="/translation">
          <link rel="alternate" type="application/atom+xml" href="https://user:pass@example.org/feed">
          <link rel="alternate" type="application/atom+xml" href="https://[malformed">
          <link rel="alternate" type="application/atom+xml" href="javascript:ignored">
          </head><body><link rel="alternate" type="application/rss+xml" href="/other"></body></html>"""
        with patch.object(feeds, "_public_url_opener") as factory:
            factory.return_value.open.return_value = FakeResponse(page)
            result = feeds.fetch_snapshot("https://example.org", discover=True)
            self.assertEqual({"https://example.org/blog/rss.xml": "Updates",
                              "https://example.org/atom": "Atom"}, result.alternatives)
            factory.return_value.open.assert_called_once()
            factory.return_value.open.return_value = FakeResponse(b"<html><head></head></html>")
            with self.assertRaisesRegex(ValueError, "does not advertise a feed"):
                feeds.fetch_snapshot("https://example.org", discover=True)

    def test_podcast_prefers_an_episode_page_then_audio_or_video_enclosure(self):
        snapshot = self.fetch(b"""<rss version="2.0"><channel><title>Music</title>
          <item><title>Trailer</title><guid isPermaLink="false">episode1</guid>
          <enclosure type="audio/mpeg" url="https://cdn.example.org/trailer.mp3"/></item>
          <item><title>Live show</title><link>https://example.org/live</link>
          <enclosure type="audio/mpeg" url="https://cdn.example.org/live.mp3"/></item>
          <item><title>Interview</title>
          <enclosure type="video/mp4" url="https://example.org/clip.mp4"/></item>
          <item><title>Only an image</title>
          <enclosure type="image/png" url="https://example.org/cover.png"/></item>
          </channel></rss>""")
        self.assertEqual(["https://cdn.example.org/trailer.mp3", "https://example.org/live",
                          "https://example.org/clip.mp4"], [i["url"] for i in snapshot.entries])

    def test_atom_body_can_supply_a_plain_text_excerpt(self):
        snapshot = self.fetch(b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Releases</title>
          <entry><title>Version 1</title><link href="https://example.org/release"/>
          <content type="html">&lt;p&gt;First &lt;b&gt;stable&lt;/b&gt; build.&lt;/p&gt;</content>
          </entry></feed>""")
        self.assertEqual("First stable build.", snapshot.entries[0]["summary"])

    def test_plain_feed_extracts_credit_and_classifies_sport(self):
        rss = b"""<rss version="2.0"><channel><title>News</title>
        <item><title>World news</title><link>https://example.com/world</link>
        <author>Jane Doe, Reuters</author></item>
        <item><title>Sport news</title><link>https://example.com/sport/1</link></item>
        <item><title>More sport</title><link>https://example.com/other</link>
        <category>Sports</category></item></channel></rss>"""
        opener = MagicMock()
        opener.open.return_value = FakeResponse(rss)
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            snapshot = feeds.fetch_snapshot("https://example.com/rss")
        self.assertEqual(
            ["World news", "Sport news", "More sport"],
            [entry["headline"] for entry in snapshot.entries],
        )
        self.assertEqual("Reuters", snapshot.entries[0]["credit"])
        self.assertEqual("https://example.com/world", snapshot.entries[0]["url"])
        self.assertFalse(snapshot.entries[0]["sport"])
        self.assertTrue(snapshot.entries[1]["sport"])
        self.assertTrue(snapshot.entries[2]["sport"])

    def test_compressed_feed_cannot_bypass_size_limit(self):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(gzip.compress(RSS))
        with patch.object(feeds, "_public_url_opener", return_value=opener), \
             patch.object(feeds, "MAX_FEED_BYTES", 256):
            with self.assertRaisesRegex(ValueError, "larger than 4 MB"):
                feeds.fetch_snapshot("https://example.com/rss")

    def test_invalid_gzip_is_reported_as_fetch_error(self):
        corrupt_deflate = bytearray(gzip.compress(RSS))
        corrupt_deflate[10] = (corrupt_deflate[10] & 0xF9) | 0x06
        for body in (b"\x1f\x8bnot gzip", gzip.compress(RSS)[:-5], bytes(corrupt_deflate)):
            with self.subTest(body=body):
                opener = MagicMock()
                opener.open.return_value = FakeResponse(body)
                with patch.object(feeds, "_public_url_opener", return_value=opener):
                    with self.assertRaisesRegex(ValueError, "Could not fetch feed"):
                        feeds.fetch_snapshot("https://example.com/rss")

    def fetch(self, raw):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(raw)
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            return feeds.fetch_snapshot("https://news.un.org/feed/subscribe/en/news/all/rss.xml")

    def test_plain_xml_remains_supported(self):
        self.assertEqual("UN News", self.fetch(RSS).title)

    def test_gzip_expansion_is_bounded(self):
        raw = gzip.compress(b" " * (feeds.MAX_FEED_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "larger than 4 MB"):
            self.fetch(raw)

    def test_invalid_gzip_is_reported_as_a_feed_error(self):
        with self.assertRaisesRegex(ValueError, "Could not fetch feed"):
            self.fetch(b"\x1f\x8btruncated")

    def test_feed_metadata_and_sport_filter_reach_normalized_entries(self):
        raw = b"""<rss version="2.0"><channel><title>News</title>
        <item><title>Security Council meets on Sudan ceasefire</title>
        <link>https://example.com/world</link><author>Reuters</author></item>
        <item><title>Local bakery opens</title><link>https://example.com/local</link>
        <description>Also today: Russia and Ukraine negotiate a ceasefire</description></item>
        <item><title>Football match</title><link>https://example.com/sport/1</link></item>
        </channel></rss>"""
        entries = self.fetch(raw).entries
        self.assertEqual(3, len(entries))
        self.assertEqual("Reuters", entries[0]["credit"])
        self.assertTrue(entries[0]["geopolitical"])
        self.assertFalse(entries[1]["geopolitical"])
        self.assertIn("not geopolitical", entries[1]["topic_reason"])
        self.assertTrue(entries[2]["sport"])
        self.assertFalse(entries[2]["geopolitical"])

    def test_plain_feed_is_still_parsed(self):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(RSS)
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            snapshot = feeds.fetch_snapshot("https://news.un.org/feed.xml")
        self.assertEqual("UN News", snapshot.title)
        self.assertEqual(1, len(snapshot.entries))

    def test_gzip_body_without_content_encoding_header_is_decoded(self):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(gzip.compress(RSS))
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            snapshot = feeds.fetch_snapshot("https://news.un.org/feed/subscribe/en/news/all/rss.xml")
        self.assertEqual(["Security Council meets on Sudan ceasefire"], [e["headline"] for e in snapshot.entries])
        self.assertEqual("Associated Press", snapshot.entries[0]["credit"])

    def test_gzip_expansion_over_feed_limit_is_rejected(self):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(gzip.compress(b"x" * 4_000_001))
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "larger than 4 MB"):
                feeds.fetch_snapshot("https://news.un.org/feed/subscribe/en/news/all/rss.xml")

    def test_decompressed_feed_size_is_limited(self):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(gzip.compress(b"x" * 4_000_001))
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "larger than 4 MB"):
                feeds.fetch_snapshot("https://news.un.org/feed.xml")

    def test_truncated_gzip_is_rejected(self):
        opener = MagicMock()
        opener.open.return_value = FakeResponse(gzip.compress(RSS)[:-8])
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "Could not fetch feed"):
                feeds.fetch_snapshot("https://news.un.org/feed.xml")

    def test_wire_credit_and_sport_filter_are_applied_to_entries(self):
        raw = b"""<rss version="2.0"><channel><title>News</title>
        <item><title>World news</title><link>https://example.org/world/1</link>
        <author>Jane Doe, Reuters</author></item>
        <item><title>Match results</title><link>https://example.org/sport/2</link></item>
        <item><title>More results</title><link>https://example.org/news/3</link>
        <category>Sport</category></item></channel></rss>"""
        opener = MagicMock()
        opener.open.return_value = FakeResponse(raw)
        with patch.object(feeds, "_public_url_opener", return_value=opener):
            snapshot = feeds.fetch_snapshot("https://example.org/feed.xml")
        self.assertEqual(
            ["World news", "Match results", "More results"],
            [entry["headline"] for entry in snapshot.entries],
        )
        self.assertEqual("Reuters", snapshot.entries[0]["credit"])
        self.assertTrue(snapshot.entries[1]["sport"])
        self.assertTrue(snapshot.entries[2]["sport"])

    def test_feed_url_resolving_to_private_address_is_refused(self):
        private = [(2, 1, 6, "", ("127.0.0.1", 443))]
        with patch.object(netsafe.socket, "getaddrinfo", return_value=private):
            with self.assertRaisesRegex(ValueError, "public IP"):
                feeds.fetch_snapshot("https://internal.example/feed.xml")


if __name__ == "__main__":
    unittest.main()
