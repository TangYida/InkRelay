"""Use real files, including a simulated SMB editor replacing the file."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from inkrelay.cli import main
from inkrelay.models import build_responder
from inkrelay.storage import Storage, Paused, MARKER, MAX_BYTES, INBOX
from inkrelay.watcher import Watcher, recent


class InboxTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp / "收件箱"
        self.file = self.root / INBOX
        self.base = self.tmp / "state"
        self.store = Storage(self.root, self.base)
        with self.store.lock():
            self.assertTrue(self.store.initialize())
        self.fake = Mock(return_value="收到。")
        self.watcher = Watcher(self.store, self.fake)

    def send(self, text):
        with self.file.open("a", encoding="utf-8") as f:
            f.write(text + "\n")

    def run_one(self):
        self.watcher.tick()
        return self.watcher.tick()

    def content(self):
        return self.file.read_text(encoding="utf-8")

    def test_history_is_bounded_and_backend_specific(self):
        self.send("请记住蓝色。")
        self.run_one()
        self.watcher = Watcher(self.store, self.fake)
        self.send("什么颜色？")
        self.run_one()
        self.assertEqual(self.fake.call_args.kwargs["history"],
                         [{"user": "请记住蓝色。", "assistant": "收到。"}])
        self.watcher = Watcher(self.store, self.fake, backend="openai")
        self.send("新问题")
        self.run_one()
        self.assertEqual(self.fake.call_args.kwargs["history"], [])
        self.assertEqual(len(recent([dict(user="a", assistant="b")] * 20)), 16)
        self.assertEqual(len(recent([dict(user="a", assistant="b" * 12000)] * 2)), 1)

    def test_stable_poll_restart_and_own_replies(self):
        self.send("一")
        self.watcher.tick()
        self.send("二")
        self.watcher.tick()
        self.fake.assert_not_called()
        self.watcher.tick()
        self.assertEqual(self.fake.call_args.args[0], "一\n二")
        for _ in range(3):
            self.watcher = Watcher(self.store, self.fake)
            self.run_one()
        self.assertEqual(self.fake.call_count, 1)
        self.assertEqual(self.content().count("InkRelay · 回复"), 1)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)

    def test_smb_newlines_and_file_replacement(self):
        self.send("第一条")
        self.run_one()
        replacement = self.root / "new.tmp"
        replacement.write_bytes(b"\xef\xbb\xbf" + self.content().rstrip().replace(
            "\n", "\r\n").encode() + "\r\n第二条\r\n".encode())
        os.replace(replacement, self.file)
        self.run_one()
        self.assertEqual(self.fake.call_args.args[0], "第二条")
        self.assertNotIn(b"\n", self.file.read_bytes().replace(b"\r\n", b""))

    def test_interleaved_edit_queued_once_even_after_restart(self):
        def slow(*args, **kwargs):
            self.send("这条在等待时追加")
            return "第一个回答"
        self.fake.side_effect = slow
        self.send("第一个问题")
        self.run_one()
        self.watcher = Watcher(self.store, self.fake)
        self.fake.side_effect = None
        self.run_one()
        self.run_one()
        self.assertEqual(self.fake.call_count, 2)
        self.assertEqual(self.fake.call_args.args[0], "这条在等待时追加")
        self.assertEqual(self.content().count("这条在等待时追加"), 1)

    def test_queued_request_cannot_cross_backends(self):
        def slow(*args, **kwargs):
            self.send("第二条")
            return "回答"
        self.fake.side_effect = slow
        self.send("第一条")
        self.run_one()
        self.watcher = Watcher(self.store, self.fake, "openai")
        with self.assertRaises(Paused):
            self.run_one()
        self.assertEqual(self.fake.call_count, 1)

    def test_partial_journal_pauses_instead_of_replaying(self):
        self.store.path.write_text('{"version":1,"marker":"' + self.store.marker + '"}')
        with self.assertRaises(Paused):
            self.store.load()

    def test_endpoint_switch_does_not_forward_previous_history(self):
        self.fake.context_key = "endpoint-one"
        self.watcher = Watcher(self.store, self.fake, "openai")
        self.send("第一条")
        self.run_one()
        self.fake.context_key = "endpoint-two"
        self.watcher = Watcher(self.store, self.fake, "openai")
        self.send("这是一条独立请求")
        self.run_one()
        self.assertEqual(self.fake.call_args.kwargs["history"], [])

    def test_interrupted_model_is_not_called_again(self):
        self.fake.side_effect = KeyboardInterrupt
        self.send("一次就好")
        with self.assertRaises(KeyboardInterrupt):
            self.run_one()
        self.watcher = Watcher(self.store, self.fake)
        self.run_one()
        self.assertEqual(self.fake.call_count, 1)
        self.assertIn("中断", self.content())

    def test_crash_after_reply_before_commit(self):
        self.send("不要重复")
        with patch.object(self.watcher, "_finish", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_one()
        self.watcher = Watcher(self.store, self.fake)
        self.run_one()
        self.assertEqual(self.fake.call_count, 1)
        self.assertEqual(self.content().count("InkRelay · 回复"), 1)
        self.assertIsNone(self.store.load()["pending"])

    def test_document_recovery_and_no_overwrite(self):
        self.send("做一份提纲，保存为简报.md")
        with patch.object(self.watcher, "_publish", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_one()
        self.watcher = Watcher(self.store, self.fake)
        self.run_one()
        self.assertEqual(self.fake.call_count, 1)
        document = self.root / "简报.md"
        self.assertEqual(document.read_text(encoding="utf-8"), "收到。")
        self.send("新建 简报.md，内容为 另一个版本")
        self.run_one()
        self.assertIn("同名", self.content())
        self.assertEqual(document.read_text(encoding="utf-8"), "收到。")
        self.assertEqual(self.fake.call_count, 1)

    def test_old_edit_pauses_until_reset(self):
        self.send("第一条")
        self.run_one()
        self.file.write_text("修改了以往记录", encoding="utf-8")
        with self.assertRaises(Paused):
            self.run_one()
        self.assertEqual(self.content(), "修改了以往记录")
        self.file.write_bytes(b"")
        self.run_one()
        self.send("新对话")
        self.run_one()
        self.assertEqual(self.fake.call_args.kwargs["history"], [])

    def test_checks_before_append(self):
        before = self.store.snapshot()
        self.send("新的内容")
        self.assertFalse(self.store.append(before, "误写"))
        self.assertNotIn("误写", self.content())

    def test_changed_mount_during_inference_does_not_publish(self):
        def unplug(*a, **kw):
            (self.root / MARKER).write_bytes(b"different share")
            return "private"
        self.fake.side_effect = unplug
        self.send("写一份提纲，保存为 result.md")
        with self.assertRaises(Paused):
            self.run_one()
        self.assertFalse((self.root / "result.md").exists())
        self.assertNotIn("private", self.content())

    def test_no_links_and_no_replay_on_init(self):
        self.assertFalse(self.store.initialize())
        with self.assertRaises(Paused):
            Storage(self.root, self.root / "state")
        with self.assertRaises(Paused):
            Storage(self.root, self.base, require_mount=True).initialize()
        with self.store.lock(), self.assertRaises(Paused):
            with self.store.lock():
                pass
        self.file.unlink()
        self.file.symlink_to(self.store.path)
        with self.assertRaises(OSError):
            self.store.snapshot()
        another = self.tmp / "busy"
        another.mkdir()
        (another / INBOX).write_bytes(b"old")
        with self.assertRaises(Paused):
            Storage(another, self.base).initialize()

    def test_file_size_and_encoding(self):
        for data in [b"a" * MAX_BYTES, b"z" * (MAX_BYTES + 1), b"\x00", b"\xff"]:
            self.file.write_bytes(data)
            with self.assertRaises(Paused):
                self.run_one()
        self.fake.assert_not_called()

    def test_missing_files_and_large_requests_fail_before_model(self):
        for text in ["附件：不存在.txt\n请归纳", "附件：../outside.md", "x" * 16001,
                     "生成网页：简介.html\n参考 https://example.org"]:
            self.send(text)
            self.run_one()
        self.fake.assert_not_called()
        self.assertIn("未启用网页读取", self.content())
        self.assertFalse((self.root / "简介.html").exists())

    def test_commands_and_journal(self):
        self.send("新建 访谈.txt，内容为 三个字")
        self.run_one()
        self.send("wc -m 访谈.txt")
        self.run_one()
        self.assertIn("共 3 个字符", self.content())
        self.fake.assert_not_called()
        self.send("附件：访谈.txt\n请概述")
        self.run_one()
        self.assertEqual(self.fake.call_args.kwargs["files"][0]["text"], "三个字")
        self.assertFalse((self.root / "journal.json").exists())

    def test_no_file_actions_from_model_text(self):
        self.fake.return_value = '{"kind":"document","filename":"oops.md","body":"test"}'
        self.send("请返回示例 JSON")
        self.run_one()
        self.assertFalse((self.root / "oops.md").exists())

    def test_page_export_demo(self):
        self.watcher = Watcher(self.store, build_responder("demo", self.store.private))
        self.send("生成网页：介绍.html\n帮我介绍 <script> 这个标签")
        self.run_one()
        page = (self.root / "介绍.html").read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)

    def test_cli_smoke(self):
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf), patch.dict(
                os.environ, {"INKRELAY_STATE_DIR": str(self.base)}):
            for mode in ("init", "doctor"):
                self.assertEqual(main([mode, str(self.root)]), 0)
            self.send("不可记录的私有测试文本")
            with patch("time.sleep"):
                self.assertEqual(main(["watch", str(self.root), "--once"]), 0)
            self.assertEqual(main(["watch", str(self.root), "--interval", "nan"]), 2)
            self.assertEqual(main(["watch", str(self.root), "--web-host", "example.org"]), 2)
            self.assertNotIn("不可记录的私有测试文本", buf.getvalue())
        self.assertIn("[Demo]", self.content())
