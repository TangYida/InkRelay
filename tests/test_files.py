"""Shared-folder tests use only synthetic, disposable documents."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inkrelay import files


class FileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "share"
        self.root.mkdir()
        (self.root / "prompt.md").write_text("private prompt", encoding="utf-8")
        self.secret = self.root.parent / "private.txt"
        self.secret.write_text("elsewhere", encoding="utf-8")

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)

    def test_explicit_and_relative_references(self):
        self.put("notes/记录.md", "\ufeff实验")
        for query in ("附件：notes/记录.md", "根据notes/记录.md 总结", "读取《记录》",
                      r"文件：notes\记录.md", "总结记录.md", "read file: 记录.md"):
            with self.subTest(query=query):
                self.assertEqual(files.sources_for(query, self.root),
                                 [{"name": "notes/记录.md", "text": "实验", "truncated": False}])

    def test_unquoted_stems_do_not_attach_private_files(self):
        self.put("会议.txt", "private")
        self.put("摘要.md", "private")
        self.assertEqual(files.sources_for("请给会议拟一个摘要", self.root), [])
        self.assertIn("error", files.sources_for("根据 missing.txt 帮我总结", self.root)[0])

    def test_windows_line_endings_and_quoted_text(self):
        self.put("notes.md", "hello")
        query = '附件：“notes.md”\r\n总结成一份“工作报告”'
        self.assertEqual(files.sources_for(query, self.root),
                         [{"name": "notes.md", "text": "hello", "truncated": False}])

    def test_duplicate_references_and_ambiguity(self):
        self.put("a/notes.txt", "a")
        query = "附件：a/notes.txt\n读取 `notes.txt`"
        self.assertEqual(len(files.sources_for(query, self.root)), 1)
        self.put("b/notes.txt", "b")
        self.assertIn("相对路径", files.sources_for("附件：notes.txt", self.root)[0]["error"])
        self.assertEqual(files.sources_for("附件：b/notes.txt", self.root)[0]["text"], "b")
        self.assertIn("error", files.sources_for("附件：missing/notes.txt", self.root)[0])

    def test_forbidden_paths(self):
        self.put(".hidden.md", "hidden")
        self.put(".drafts/report.txt", "draft")
        self.put("alt.pdf", "binary")
        for name in ("../private.txt", r"..\private.txt", ".hidden.md", ".drafts/report.txt",
                     "alt.pdf", "prompt.md", "PrOmPt.MD", "/private.txt", "C:/private.txt",
                     r"\\example\share\private.txt", "report.txt:stream", "bad\x00.md"):
            with self.subTest(name=name):
                self.assertIn("error", files.sources_for("附件：" + name, self.root)[0])

    def test_no_links_or_pipes(self):
        (self.root / "link.txt").symlink_to(self.secret)
        (self.root / "up").symlink_to(self.root.parent, target_is_directory=True)
        os.link(self.secret, self.root / "hard.txt")
        os.mkfifo(self.root / "pipe.txt")
        for name in ("link.txt", "up/private.txt", "hard.txt", "pipe.txt"):
            with self.subTest(name=name):
                self.assertIn("error", files.sources_for("附件：" + name, self.root)[0])
        self.assertNotIn(".txt", files.workspace_command("ls", self.root))
        with self.assertRaises(FileExistsError):
            files.publish_document(self.root, "link.txt", "overwrite")
        self.assertEqual(self.secret.read_text(encoding="utf-8"), "elsewhere")

    def test_content_and_budget(self):
        self.put("multibyte.txt", "好" * (files.SOURCE_LIMIT // 3 + 1))
        self.put("second.csv", "x" * files.SOURCE_LIMIT)
        self.put("third.json", "{}")
        results = files.sources_for("附件：multibyte.txt\n附件：second.csv\n附件：third.json", self.root)
        self.assertTrue(results[0]["truncated"])
        self.assertEqual(len(results[0]["text"]), files.SOURCE_LIMIT // 3)
        self.assertFalse(results[1]["truncated"])
        self.assertIn("error", results[2])
        with self.assertRaises(ValueError):
            files.workspace_command("wc -m multibyte.txt", self.root)
        for bad in (b"\x00", b"\xff"):
            self.put("bad.tsv", bad)
            self.assertIn("error", files.sources_for("附件：bad.tsv", self.root)[0])

    def test_max_files_and_scan(self):
        for i in range(7):
            self.put(f"{i}.txt", str(i))
        results = files.sources_for("\n".join(f"附件：{i}.txt" for i in range(7)), self.root)
        self.assertEqual(sum("text" in item for item in results), 6)
        self.assertIn("error", results[-1])
        with patch.object(files, "SCAN_LIMIT", 2):
            with self.assertRaises(ValueError):
                files.workspace_command("ls", self.root)

    def test_local_commands(self):
        self.put("drafts/a.md", "a\n你")
        self.assertEqual(files.workspace_command("pwd", self.root), "/")
        self.assertEqual(files.workspace_command("请运行 `ls`", self.root), "可读取的文档（含子目录）\ndrafts/a.md")
        self.assertIn("3 个字符", files.workspace_command("wc -m a.md", self.root))
        self.assertIsNone(files.workspace_command("ls && pwd", self.root))
        with self.assertRaises(ValueError):
            files.workspace_command("执行命令：date", self.root)

    def test_parsing_save_and_literal(self):
        self.assertEqual(files.document_request("新建 `笔记 1.md`，内容为 hello\nthere"),
                         ("笔记 1.md", "", "hello\nthere"))
        self.assertEqual(files.document_request("总结这段话，保存为摘要.txt。"),
                         ("摘要.txt", "总结这段话", None))
        self.assertIsNone(files.document_request("解释什么是保存。"))
        with self.assertRaises(ValueError):
            files.document_request("新建 文件.md，内容为 ")
        with self.assertRaises(ValueError):
            files.document_request("改写并保存为 ../escape.md")

    def test_validate_and_publish(self):
        for bad in ("../escape.md", "CON.txt", "COM1.md", ".out.md", "agents.md",
                    "prompt.md", "bad.csv", "note.txt:stream", "title .md", "名" * 90 + ".txt"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                files.publish_document(self.root, bad, "body")
        with self.assertRaises(ValueError):
            files.validate_name("report.html")
        self.assertEqual(files.validate_name("report.html", webpage=True), "report.html")
        with self.assertRaises(ValueError):
            files.publish_document(self.root, "long.md", "字" * 30000)
        self.assertIn("保存", files.publish_document(self.root, "one.md", "a"))
        self.assertIn("确认", files.publish_document(self.root, "one.md", "a"))
        with self.assertRaises(FileExistsError):
            files.publish_document(self.root, "one.md", "b")
        self.assertEqual((self.root / "one.md").read_text(encoding="utf-8"), "a")


if __name__ == "__main__":
    unittest.main()
