"""Offline checks for the structured article renderer."""

import base64
import hashlib
import json
import re
import unittest
from unittest.mock import patch

from inkrelay.pages import render_page


class PageTests(unittest.TestCase):
    def setUp(self):
        self.article = {
            "title": "共享文件夹里的对话",
            "intro": "一份文档，两个读者。",
            "sections": [{"heading": "第一步", "text": "写下问题。\n等待回答。"}],
        }

    def render(self, urls=()):
        return render_page(json.dumps(self.article, ensure_ascii=False), urls)

    def test_article_and_markdown_fence(self):
        self.article["sections"] *= 10
        article = self.render()
        self.assertEqual(article.count("<section>"), 10)
        self.assertIn('<span class="number">01</span>', article)
        self.assertIn('<span class="number">10</span>', article)
        self.assertIn("@media print", article)
        self.assertIn("@media (max-width:", article)
        self.assertNotIn("<footer>", article)
        fenced = "```json\r\n" + json.dumps(self.article) + "\r\n```"
        self.assertEqual(render_page(fenced), article)

    def test_csp_matches_exact_embedded_style(self):
        article = self.render()
        css = re.search(r"<style>(.*?)</style>", article, re.S)[1]
        digest = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode()
        self.assertIn("default-src 'none'", article)
        self.assertIn(f"style-src 'sha256-{digest}'", article)
        self.assertNotIn("unsafe-inline", article)

    def test_escape_all_fields_and_ignore_text_urls(self):
        text = '</title><script>alert("test")</script> & https://example.com/'
        self.article = {"title": text, "intro": text, "sections": [{"heading": text, "text": text}]}
        article = self.render()
        self.assertNotIn("<script", article)
        self.assertNotIn("href=", article)
        self.assertEqual(article.count("&lt;/title&gt;"), 5)
        self.assertIn("&quot;test&quot;", article)

    @patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network access"))
    def test_only_app_links_are_active(self, _):
        article = self.render(["https://example.org/a?x=2&y=3"])
        self.assertIn('href="https://example.org/a?x=2&amp;y=3"', article)
        self.assertIn('rel="noreferrer noopener"', article)
        self.assertEqual(article.count("<a "), 1)

    def test_bad_links(self):
        for bad in ("http://example.com", "javascript:alert(1)", "//example.com", "https://",
                    "https://private@example.com/", "https://example.com:99999", "https://bad..org",
                    "https://example.org/\nnext", "https://example.org/%zz", 'https://x.org/"test',
                    "https://bad\\@example.org/", 123):
            with self.subTest(url=bad), self.assertRaisesRegex(ValueError, "HTTPS"):
                self.render([bad])

    def test_untrusted_parse_errors_are_private(self):
        for answer in (None, "", "secret", "[]", "{", "null", "```html\nsecret\n```",
                       '{"title":"secret","title":"repeat","intro":"text","sections":[]}',
                       "[" * 2000 + "]" * 2000, "x" * 270000):
            with self.assertRaises(ValueError) as error:
                render_page(answer)
            self.assertNotIn("secret", str(error.exception))

    def test_schema_and_limits(self):
        original = self.article["sections"]
        for sections in (None, [], original * 11, [None], [{"heading": "A"}], "text"):
            self.article["sections"] = sections
            with self.assertRaises(ValueError):
                self.render()
        self.article["sections"] = original
        for obj, key, limit in ((self.article, "title", 120), (self.article, "intro", 1800),
                                (original[0], "heading", 140), (original[0], "text", 4000)):
            old = obj[key]
            for bad in ("", " ", "\x00", "\ud800", 1, "a" * (limit + 1)):
                obj[key] = bad
                with self.subTest(key=key), self.assertRaises(ValueError):
                    self.render()
            obj[key] = old
        self.article["urls"] = ["https://example.com/"]
        with self.assertRaises(ValueError):
            self.render()

    def test_final_size_in_utf8_bytes(self):
        self.article["sections"] = [{"heading": "小标题", "text": "字" * 4000}] * 6
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            self.render()


if __name__ == "__main__":
    unittest.main()
