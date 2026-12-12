"""Post formatting, matching and Bluesky requests, with no live account."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import automation
import post_text
import publisher


class ContentTests(unittest.TestCase):
    def test_news_format_does_not_change_and_link_targets_original_url(self):
        url = "https://www.example.org/report?utm_source=feed"
        text = post_text.feed_text("The headline", "Example", url, "Reuters")
        self.assertEqual("The headline\n\n(Source: Example, with Reuters)\n\nexample.org", text.build_text())
        self.assertEqual(url, text.build_facets()[0].features[0].uri)
        self.assertNotIn("with Reuters", post_text.feed_text(
            "News", "Reuters", url, "Reuters",
        ).build_text())

    def test_all_formats_preserve_source_wire_title_and_link(self):
        for name, template in automation.TEMPLATES.items():
            with self.subTest(name=name):
                options = automation.FeedOptions(template=template)
                self.assertEqual(options, automation.FeedOptions.decode(options.encode()))
                builder = post_text.feed_text(
                    "Episode {link} 🎙️", "My show", "https://example.org/12", "AFP",
                    template=template, summary="Something new {title} " * 50,
                )
                text = builder.build_text()
                self.assertIn("Episode {link} 🎙️", text)
                self.assertIn("My show, with AFP", text)
                self.assertLessEqual(post_text.character_count(text), 300)
                link = builder.build_facets()[0]
                self.assertEqual("https://example.org/12", link.features[0].uri)
                self.assertEqual(b"example.org", text.encode()[link.index.byte_start:link.index.byte_end])

    def test_invalid_template_fields_never_trigger_python_formatting(self):
        for template in (
            "{title}", "{title}{source}{link}{link}", "{summary}{title}{link}",
            "{title}{source}{link}{title.__class__}", "{title}{source}{link}{unknown}",
            "{title}{source}{link}{summary}{summary}", "{title}{source}{link}" + "X" * 300,
        ):
            with self.subTest(template=template), self.assertRaises(ValueError):
                automation.FeedOptions(template=template)

    def test_excerpt_is_optional_and_only_excerpt_may_be_shortened(self):
        template = "{title}\n\n{summary}\n\n{source} · {link}"
        def make(title, summary):
            return post_text.feed_text(
                title, "Source", "https://site.test/article", template=template, summary=summary,
            ).build_text()
        self.assertEqual("Headline\n\nSource · site.test", make("Headline", ""))
        result = make("Headline", "🦇" * 500)
        self.assertEqual(300, post_text.character_count(result))
        self.assertTrue(result.endswith("…\n\nSource · site.test"))
        self.assertLessEqual(len(make("Title", "👨‍👩‍👧‍👦" * 500).encode()), 3000)
        with self.assertRaisesRegex(ValueError, "post-length limit"):
            make("🚲" * 290, "Optional")

    def test_graphemes_and_bytes(self):
        post_text.validate_text("e\u0301" * 300)
        post_text.validate_text("🌻" * 300)
        for invalid in ("", "\n\t ", "x" * 301, "👨‍👩‍👧‍👦" * 150):
            with self.assertRaises(ValueError):
                post_text.validate_text(invalid)

    def test_original_post_facets_use_utf8_offsets_and_preserve_punctuation(self):
        value = "✨ 今日 #音楽\nhttps://example.org/podcast. (#Music) #42"
        builder = post_text.original_text(value)
        self.assertEqual(value, builder.build_text())
        facets = builder.build_facets()
        self.assertEqual(["#音楽", "https://example.org/podcast", "#Music"], [
            value.encode()[f.index.byte_start:f.index.byte_end].decode() for f in facets
        ])
        self.assertEqual("音楽", facets[0].features[0].tag)
        self.assertEqual("https://example.org/podcast", facets[1].features[0].uri)

    def test_tags_and_urls_in_untrusted_feed_text_do_not_create_extra_facets(self):
        b = post_text.feed_text(
            "#headline https://example.net", "#source", "https://example.org/a",
            template="#FromTheStudio {title} · {source} {link}",
        )
        self.assertEqual(2, len(b.build_facets()))
        self.assertEqual("FromTheStudio", b.build_facets()[0].features[0].tag)
        self.assertEqual("https://example.org/a", b.build_facets()[1].features[0].uri)

    def test_keywords_are_literal_unicode_case_insensitive_and_exclusions_win(self):
        filters = automation.Filters.from_form({
            "include": " Épisode 4, C++, , album ", "exclude": "Live, beta",
        })
        self.assertIsNone(filters.reason("ÉPISODE 42", False))
        self.assertIsNone(filters.reason("C++ tutorial", False))
        self.assertIn("Excluded", filters.reason("My live album", False))
        self.assertIn("No included", filters.reason("Episode four", False))
        self.assertIn("No included", filters.reason("Cat photos", False))
        self.assertIsNone(automation.Filters(topic="all").reason("Pet photos", True))
        self.assertIsNotNone(automation.Filters(topic="geopolitics").reason("Pet photos", False))

    def test_invalid_options_are_rejected(self):
        for bad in ({"topic":"bad"}, {"include":"X" * 501}, {"card":"photo"}, {"similar":"maybe"}):
            with self.subTest(form=bad), self.assertRaises(ValueError):
                automation.FeedOptions.from_form(bad)


class CustomFeedInputTests(unittest.TestCase):
    def test_resolves_creator_handle_independently_of_posting_account(self):
        resolve = MagicMock(return_value="did:plc:creator")
        expected = "at://did:plc:creator/app.bsky.feed.generator/MyFeed"
        self.assertEqual(expected, automation.feed_uri(
            "https://bsky.app/profile/Creator.Example/feed/MyFeed?share=abc", resolve,
        ))
        resolve.assert_called_once_with("creator.example")
        self.assertEqual(expected, automation.feed_uri(
            "at://creator.example/app.bsky.feed.generator/MyFeed", resolve,
        ))
        resolve.reset_mock()
        self.assertEqual(expected, automation.feed_uri(expected, resolve))
        self.assertEqual(expected, automation.feed_uri(
            "https://bsky.app/profile/did%3Aplc%3Acreator/feed/MyFeed/", resolve,
        ))
        resolve.assert_not_called()

    def test_invalid_feed_inputs_are_rejected_before_network(self):
        resolve = MagicMock()
        for value in ("", "https://example.com/profile/test.com/feed/music",
                      "https://bsky.app/profile/creator.dev/post/one",
                      "at://did:plc:owner/app.bsky.feed.post/one",
                      "at://did:plc:owner/app.bsky.feed.generator/..",
                      "at://name/app.bsky.feed.generator/key",
                      "https://bsky.app/profile/user.dev/feed/abc%2Fdef",
                      "https://bsky.app/profile/user.dev/feed/a b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                automation.feed_uri(value, resolve)
        resolve.assert_not_called()


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.poster = publisher.BlueskyPublisher("studio.example", "fake")
        self.client = MagicMock()
        self.client.me.did = "did:plc:studio"
        self.client.get_current_time_iso.return_value = "2026-10-01T00:00:00Z"
        self.repo = self.client.com.atproto.repo
        self.uri = "at://did:plc:studio/app.bsky.feed.post/key"
        self.repo.create_record.return_value = SimpleNamespace(uri=self.uri)
        self.poster._client = self.client

    def original(self, **kwargs):
        return self.poster.post_original(
            text="Hello #world", scheduled_at="2026-10-01T00:00:00Z", post_id=7,
            language="pt-BR", **kwargs,
        )

    def test_original_has_no_feed_or_image_dependency_and_recovers_a_lost_response(self):
        with patch.object(publisher, "_fetch_article_preview") as fetch:
            self.assertEqual(self.uri, self.original(expected_did="did:plc:studio"))
            self.repo.create_record.side_effect = TimeoutError()
            self.repo.get_record.return_value = SimpleNamespace(
                uri=self.uri, value={"text": "Hello #world"}
            )
            self.assertEqual(self.uri, self.original(expected_did="did:plc:studio"))
        fetch.assert_not_called()
        self.client.upload_blob.assert_not_called()
        first, second = (call.args[0] for call in self.repo.create_record.call_args_list)
        self.assertEqual(first.rkey, second.rkey)
        self.assertEqual(first.rkey, self.repo.get_record.call_args.args[0].rkey)
        self.assertEqual("Hello #world", first.record.text)
        self.assertEqual(["pt-BR"], first.record.langs)
        self.assertIsNone(first.record.embed)
        self.assertEqual("world", first.record.facets[0].features[0].tag)

    def test_different_account_refuses_to_send(self):
        with self.assertRaisesRegex(ValueError, "different Bluesky account"):
            self.original(expected_did="did:plc:other")
        self.repo.create_record.assert_not_called()

    def test_existing_unrelated_text_is_not_recovered(self):
        self.repo.create_record.side_effect = TimeoutError()
        self.repo.get_record.return_value = SimpleNamespace(uri=self.uri, value={"text":"Other"})
        with self.assertRaisesRegex(RuntimeError, "different content"):
            self.original(expected_did="did:plc:studio")

    def test_link_only_and_logo_mode_do_not_fetch_the_page(self):
        options = dict(headline="New!", source_name="Studio", logo_alt="", logo_path=None,
                       article_url="https://example.org/item", language="")
        with patch.object(publisher, "_fetch_article_preview") as fetch:
            self.poster.post_story(card="logo", **options)
            self.assertEqual(
                "New!", self.repo.create_record.call_args.args[0].record.embed.external.title
            )
            self.poster.post_story(card="link", **options)
            record = self.repo.create_record.call_args.args[0].record
            self.assertIsNone(record.embed)
            self.assertIsNone(record.langs)
            self.repo.create_record.side_effect = TimeoutError()
            self.repo.get_record.return_value = SimpleNamespace(uri=self.uri, value=record)
            self.assertEqual(self.uri, self.poster.post_story(card="link", **options))
            record.facets[0].features[0].uri = "https://example.org/another"
            with self.assertRaisesRegex(RuntimeError, "different article"):
                self.poster.post_story(card="link", **options)
        fetch.assert_not_called()
        self.client.upload_blob.assert_not_called()


if __name__ == "__main__":
    unittest.main()
