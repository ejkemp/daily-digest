import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.generate import template_digest
from src.sources import philosophy as blogs


def page(*hours):
    items = "".join(
        f"<item><title>Post {hour}</title><link>https://example.org/{hour}</link>"
        f"<pubDate>Tue, 29 Dec 2026 {hour}:00:00 +0000</pubDate>"
        "<content:encoded><![CDATA[<p>Real body</p>]]></content:encoded></item>"
        for hour in hours
    )
    return Mock(content=(
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        f"<channel><title>Blog</title>{items}</channel></rss>"
    ).encode(), status_code=200)


class PhilosophyTests(unittest.TestCase):
    until = dt.datetime(2026, 12, 29, 15, tzinfo=dt.UTC)

    @patch.object(blogs.requests, "get")
    def test_window_pagination_and_duplicate(self, get):
        get.side_effect = [page(16, 15, 14), page(14, 13, 12, 11)]
        posts = blogs.fetch({}, "leiterreports", self.until.replace(hour=12), self.until)
        self.assertEqual([p["title"] for p in posts], ["Post 13", "Post 14", "Post 15"])
        self.assertEqual(posts[0]["content"], "Real body")
        self.assertEqual(get.call_args.kwargs["params"], {"paged": 2})

    @patch.object(blogs.requests, "get")
    def test_heap_roundups_only_excluded_from_daily_nous(self, get):
        response = page(15, 14, 13, 12)
        response.content = response.content.replace(b"Post 15", b"Mini-Heap").replace(
            b"Post 14", b"Link Heap #42"
        )
        get.return_value = response
        since = self.until.replace(hour=12)
        posts = blogs.fetch({}, "dailynous", since, self.until)
        self.assertEqual([p["title"] for p in posts], ["Post 13"])
        self.assertEqual(len(blogs.fetch({}, "leiterreports", since, self.until)), 3)

    def test_rerun_and_independent_recovery(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            blogs, DATA_DIR=Path(tmp), DIGESTS_DIR=Path(tmp)
        ):
            for day in ("2026-12-27", "2026-12-29"):
                Path(tmp, day + ".md").touch()
            previous = self.until - dt.timedelta(days=2)
            older = previous - dt.timedelta(days=1)
            Path(tmp, "2026-12-27.json").write_text(json.dumps({
                "generated_at": previous.isoformat(),
                "sources": {"dailynous": {"ok": False, "retry_since": older.isoformat()}},
            }))
            self.assertEqual(blogs.previous_cutoff("dailynous", self.until), older)
            self.assertEqual(blogs.previous_cutoff("leiterreports", self.until), previous)

    def test_fallback(self):
        data = {"sources": {name: {"items": [{"title": name, "url": url}]}
                            for name, url in blogs.FEEDS.items()}}
        digest = template_digest(data)
        for heading in ("Daily Nous", "Leiter Reports"):
            self.assertIn("## " + heading, digest)
