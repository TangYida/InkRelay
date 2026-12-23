"""Distribution-facing checks with the CLI and temporary, synthetic workspaces."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest


class CommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.shared = self.tmp / "Shared Folder"
        self.env = dict(PATH=os.environ.get("PATH", ""), HOME=str(self.tmp),
                        INKRELAY_STATE_DIR=str(self.tmp / "state"))

    def command(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "inkrelay", *args],
                              capture_output=True, env=self.env, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        return proc.stdout.decode()

    def test_offline_walkthrough(self):
        self.assertIn("5 项检查通过", self.command("demo"))
        self.assertFalse((self.tmp / "state").exists())

    def test_subprocess_roundtrip_with_cli_standin(self):
        # Exercise real stdin, JSONL and cwd isolation. The stub cannot access a real model.
        standin = self.tmp / "fake-codex"
        standin.write_text(f"#!{sys.executable}\n" + '''
import sys, json
from pathlib import Path
assert not list(Path.cwd().iterdir())
assert "--ephemeral" in sys.argv and "read-only" in sys.argv
body = json.loads(sys.stdin.buffer.read().decode().splitlines()[-1])
assert body["files"][0]["text"] == "星期六"
assert "说明时间" in body["message"]
for obj in [{"type":"thread.started"}, {"type":"turn.started"},
            {"type":"item.completed", "item":{"type":"agent_message","text":"活动定在星期六。"}},
            {"type":"turn.completed"}]:
    print(json.dumps(obj))
''', encoding="utf-8")
        standin.chmod(0o700)
        self.env["INKRELAY_CODEX_BIN"] = str(standin)
        self.command("init", self.shared)
        (self.shared / "活动.txt").write_text("星期六", encoding="utf-8")
        inbox = self.shared / "prompt.md"
        inbox.write_text("附件：活动.txt\n请说明时间，保存为邀请.md", encoding="utf-8")
        args = ["watch", self.shared, "--once", "--interval", "0.1", "--backend", "codex"]
        self.assertIn("已回复", self.command(*args))
        self.assertIn("空闲", self.command(*args))
        self.assertEqual((self.shared / "邀请.md").read_text(encoding="utf-8"), "活动定在星期六。")
        self.assertEqual(inbox.read_text(encoding="utf-8").count("已保存"), 1)


if __name__ == "__main__":
    unittest.main()
