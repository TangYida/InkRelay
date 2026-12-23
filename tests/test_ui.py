"""Loopback client checks against an actual watcher and temporary shared folder."""
import codecs
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
import hashlib
from http.client import HTTPConnection
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from inkrelay import ui
from inkrelay.cli import main
from inkrelay.storage import INBOX, MARKER, MAX_BYTES, Storage
from inkrelay.watcher import RESERVE, Watcher


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "共享笔记"
        self.file = self.root / INBOX
        self.store = Storage(self.root, Path(tmp.name) / "state")
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(self.store.lock())
        self.store.initialize()
        self.model = Mock(return_value="已了解。")
        self.watcher = Watcher(self.store, self.model)
        # Exercise the full HTTP stack without opening a port during offline tests.
        stack.enter_context(patch.object(ui.ChatServer, "server_bind",
                                         lambda obj: setattr(obj, "server_port", 8271)))
        stack.enter_context(patch.object(ui.ChatServer, "server_activate"))
        self.server = stack.enter_context(ui.ChatServer(Storage(self.root, self.store.base)))

    def request(self, path="/api/inbox", data=None, status=200, headers=None):
        conn = HTTPConnection(self.server.host)
        sent, received = bytearray(), bytearray()
        conn.sock = Mock()
        conn.sock.sendall.side_effect = sent.extend
        fields = {"X-InkRelay": self.server.token, "Origin": "http://" + self.server.host,
                  "Content-Type": "application/json"}
        if headers is not None:
            fields.update(headers)
        if data is not None and not isinstance(data, bytes):
            data = json.dumps(data).encode()
        try:
            conn.request("GET" if data is None else "POST", path, data, fields)
            peer = Mock()
            peer.makefile.return_value = BytesIO(sent)
            peer.sendall.side_effect = received.extend
            self.server.finish_request(peer, ("127.0.0.1", 1234))
            conn.sock.makefile.return_value = BytesIO(received)
            response = conn.getresponse()
            payload = response.read()
            if status is None:
                return response.status
            self.assertEqual(response.status, status, payload[:256])
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            if response.getheader("Content-Type").startswith("text/html"):
                return payload
            result = json.loads(payload)
            if status >= 400:
                self.assertIsInstance(result["error"], str)
            return result
        finally:
            conn.close()

    def test_cli_page_and_access_rules(self):
        buf = StringIO()
        with redirect_stdout(buf), patch.object(ui.ChatServer, "serve_forever"), patch.object(
                ui.webbrowser, "open") as opener:
            self.assertEqual(main(["ui", str(self.root), "--state-dir", str(self.store.base),
                                   "--no-open", "--port", "0"]), 0)
            opener.assert_not_called()
        self.assertIn("http://127.0.0.1:", buf.getvalue())
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        page = self.request("/", headers={"X-InkRelay": ""})
        self.assertEqual(page, Path(ui.__file__).with_name("chat.html").read_bytes())
        self.assertNotIn(self.server.token.encode(), page)
        for headers in [{"Host": "example.org"}, {"Origin": "null"},
                        {"Origin": "https://example.org"}, {"X-InkRelay": ""}]:
            self.request(headers=headers, status=403)
            self.request("/api/send", {}, 403, headers)
        self.request("/prompt.md", status=404)
        self.assertEqual(self.file.read_bytes(), b"")

    def test_real_watcher_roundtrip(self):
        (self.root / "书单").mkdir()
        (self.root / "书单/摘录.txt").write_text("周六下午", encoding="utf-8")
        (self.root / ".private.txt").touch()
        self.assertEqual(self.request("/api/files"), {"files": ["书单/摘录.txt"]})
        self.file.write_bytes(codecs.BOM_UTF8 + b"\r\n")
        first = self.request()
        self.assertEqual(first["name"], self.root.name)
        self.assertEqual(first["text"], "\n")
        self.assertEqual(first["size"], 5)
        self.assertEqual(first["version"], hashlib.sha256(self.file.read_bytes()).hexdigest())
        data = {"version": first["version"], "message": "附件：书单/摘录.txt\n请提取时间。"}
        journal = self.store.path.read_bytes()
        pending = self.request("/api/send", data)
        self.assertEqual(self.store.path.read_bytes(), journal)
        self.assertIn(data["message"], pending["text"])
        self.assertTrue(self.file.read_bytes().startswith(codecs.BOM_UTF8))
        self.assertNotIn(b"\n", self.file.read_bytes().replace(b"\r\n", b""))
        self.model.assert_not_called()
        self.request("/api/send", data, 409)
        self.request("/api/send", dict(version=pending["version"], message="下一条"), 409)
        self.watcher.tick()
        self.assertIn("已回复", self.watcher.tick())
        answer = self.request()
        self.assertIn("已接收", answer["text"])
        self.assertIn("已了解。", answer["text"])
        self.assertEqual(self.model.call_args.kwargs["files"][0]["text"], "周六下午")
        self.request("/api/send", dict(version=answer["version"], message="再说一遍"))
        self.watcher.tick()
        self.watcher.tick()
        self.assertEqual(len(self.model.call_args.kwargs["history"]), 1)
        self.assertEqual(self.request()["text"].count("InkRelay · 回复"), 2)

    def test_reject_bad_data_including_byte_reserve(self):
        version = self.request()["version"]
        for data in [b"{", b"\xff", [], {}, {"message": "x"}, {"version": version}]:
            self.request("/api/send", data, 400)
        for message in [" ", None, 1, "\x00", "\r", "\ud800", "x" * 16001]:
            self.request("/api/send", dict(version=version, message=message), 400)
        self.assertEqual(self.file.read_bytes(), b"")
        self.file.write_bytes(b" " * (MAX_BYTES - RESERVE - 2))
        data = dict(version=self.request()["version"], message="好")
        self.request("/api/send", data, 409)
        (self.root / MARKER).write_bytes(b"unplugged")
        self.request(status=409)
        self.request("/api/files", status=409)
        self.request("/api/send", data, 409)

    def test_concurrent_tabs_and_external_changes(self):
        prior_version = self.request()["version"]
        self.file.write_text("手动输入", encoding="utf-8")
        self.request("/api/send", dict(version=prior_version, message="不合并"), 409)
        self.assertEqual(self.request()["text"], "手动输入")
        self.watcher.tick()
        self.watcher.tick()
        version = self.request()["version"]

        def send(message):
            return self.request("/api/send", dict(version=version, message=message), status=None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(send, ["甲", "乙"])), [200, 409])
        text = self.request()["text"]
        self.assertEqual(text.count("甲") + text.count("乙"), 1)


if __name__ == "__main__":
    unittest.main()
