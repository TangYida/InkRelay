"""Local checks on the entry points users see after extracting the package."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

from inkrelay import __version__

ROOT = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids, self.links, self.references = [], [], []
        self.source = (ROOT / path).read_text(encoding="utf-8")
        self.feed(self.source)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a":
            self.links.append(attrs["href"])
        if tag == "use":
            self.references.append(attrs["href"].removeprefix("#"))
        if "aria-controls" in attrs:
            self.references.append(attrs["aria-controls"])


class DeliveryTests(unittest.TestCase):
    def test_both_introduction_pages_lead_to_same_chat(self):
        for name in ["invitation.html", "examples/invitation.html"]:
            page = Page(name)
            self.assertIn("<title>怎么在别的电脑上使用本机的 Codex</title>", page.source)
            self.assertIn(__version__, page.source)
            links = [href for href in page.links if not href.startswith("#")]
            self.assertTrue(links)
            for link in links:
                self.assertEqual(((ROOT/name).parent / link).resolve(), ROOT/"chat.html")
            for anchor in (href[1:] for href in page.links if href.startswith("#")):
                self.assertIn(anchor, page.ids)

    def test_client_and_server_assets_match(self):
        self.assertEqual((ROOT/"chat.html").read_bytes(), (ROOT/"inkrelay/chat.html").read_bytes())
        for name in ["chat.html", "invitation.html"]:
            page = Page(name)
            self.assertIn("color-scheme:dark", page.source)
            self.assertIn("#080908", page.source)
            self.assertEqual(len(page.ids), len(set(page.ids)))
            ids = set(page.references + re.findall(r"\$\('([\w-]+)'\)", page.source))
            self.assertFalse(ids - set(page.ids))

    def test_readme_has_examples_and_launchers(self):
        for path in ROOT.glob("**/*.md"):
            if path.name == "CODEX_HANDOFF.md":
                continue
            text = path.read_text(encoding="utf-8")
            for link in re.findall(r'\]\(([^)]+)\)', text):
                if not link.startswith(("https://", "#")):
                    self.assertTrue((path.parent / link).is_file(), link)
        text = (ROOT/"README.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(text.count("](docs/images/"), 3)
        for entry in ("Start.command", "Connect.cmd", "Mount.command"):
            self.assertTrue((ROOT/entry).is_file())
            self.assertIn(entry, text)
        self.assertNotRegex(text, r"python3 -m|开发和复核|mermaid")
