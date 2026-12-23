"""Exercise the user-facing launcher using real inboxes, without network access."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from inkrelay import ui
from inkrelay.cli import main
from inkrelay.storage import INBOX, Storage


class StartTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.demo = self.home / "InkRelay-Demo"
        self.real = self.home / "InkRelay-Inbox"
        self.state = self.home / "state"
        self.env = {"HOME": str(self.home), "INKRELAY_STATE_DIR": str(self.state),
                    "PATH": os.environ["PATH"]}
        stack.enter_context(patch.dict(os.environ, self.env))
        self.out = stack.enter_context(redirect_stdout(StringIO()))
        stack.enter_context(redirect_stderr(self.out))

    def test_cli_launcher_and_restart(self):
        script = Path(__file__).resolve().parents[1] / "Start.command"

        def chat(*options, text):
            # sh also works when an archive extractor drops the executable bit.
            command = ["sh", str(script), "--cli", "--interval", "0.1", *options]
            result = subprocess.run(command, cwd=self.home, env=self.env, input=text,
                                    text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        standin = self.home / "test-codex"
        standin.write_text(f"#!{sys.executable}\n" + '''
import json, sys
request = json.loads(sys.stdin.buffer.read().decode().splitlines()[-1])
assert request['message'] == '你好'
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"再会。"}}))
print(json.dumps({"type":"turn.completed"}))
''', encoding="utf-8")
        standin.chmod(0o700)
        self.env["INKRELAY_CODEX_BIN"] = str(standin)
        self.assertIn("历史对话 0 轮", chat("--demo", text="先起草\n/exit\n"))
        self.assertFalse(self.real.exists())
        self.assertIn("历史对话 1 轮", chat("--demo", text="再润色\n"))
        demo_log = (self.demo / INBOX).read_text(encoding="utf-8")
        self.assertEqual(demo_log.count("InkRelay · 回复"), 2)
        self.assertNotIn("/exit", demo_log)
        self.assertIn("再会。", chat(text="你好\n/exit\n"))
        self.assertNotIn("先起草", (self.real / INBOX).read_text(encoding="utf-8"))

    def test_gui_starts_watcher_and_cleans_up_on_interrupt(self):
        store = Storage(self.demo, self.state)
        serving, stopped = Event(), Event()

        def run_server():
            serving.set()
            stopped.wait(5)

        def open_page(url):
            self.assertTrue(serving.wait(2))
            self.assertTrue(url.startswith("http://127.0.0.1:8765/#"))
            store.load()
            ui.submit(store, {"version":ui.read_inbox(store)["version"], "message":"请帮我写一段话"})
            return True

        with patch.object(ui.ChatServer, "server_bind", lambda s: setattr(s, "server_port", 8765)), \
                patch.object(ui.ChatServer, "server_activate"), \
                patch.object(ui.ChatServer, "serve_forever", side_effect=run_server), \
                patch.object(ui.ChatServer, "shutdown", side_effect=stopped.set), \
                patch.object(ui.webbrowser, "open", side_effect=open_page) as opener, \
                patch("time.sleep", side_effect=[None, KeyboardInterrupt]):
            self.assertEqual(main(["start", "--demo"]), 130)
        opener.assert_called_once()
        self.assertTrue(stopped.is_set())
        with store.lock():
            self.assertIsNone(store.load()["pending"])
            self.assertIn("[Demo]", store.snapshot().decode("utf-8"))

    def test_launch_without_browser_permissions_uses_terminal_only_for_interactive_sessions(self):
        with patch.object(ui, "ChatServer", side_effect=PermissionError(1, "port")), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("inkrelay.start._terminal", return_value=0) as console:
            self.assertEqual(main(["start", "--demo"]), 0)
            self.assertEqual(main(["start", "--demo", "--no-open"]), 2)
            self.assertEqual(main(["start", "--demo", "--port", "8999"]), 2)
            console.assert_called_once()

    def test_existing_watcher_and_demo_isolation(self):
        root = self.home / "共享 目录"
        store = Storage(root, self.state)
        with store.lock(), patch("inkrelay.start.build_responder") as responder, \
                patch.object(ui, "serve", return_value=0) as serve:
            store.initialize()
            self.assertEqual(main(["start", str(root)]), 0)
            self.assertEqual(serve.call_args.args[0].root, root)
            self.assertEqual(main(["start", str(root), "--demo"]), 2)
            self.assertEqual(main(["start", str(root), "--cli"]), 2)
            serve.assert_called_once()
            responder.assert_not_called()

    def test_protect_directory_and_mount_before_opening(self):
        self.demo.mkdir()
        target = self.demo / INBOX
        target.write_text("保留", encoding="utf-8")
        with patch.object(ui.webbrowser, "open") as opener:
            for flags in [[], ["--require-mount"], [str(self.demo), "--require-mount"],
                          ["--web-host", "example.org"], ["--interval", "nan"]]:
                self.assertEqual(main(["start", "--demo", *flags]), 2)
            opener.assert_not_called()
        self.assertEqual(target.read_text(encoding="utf-8"), "保留")
        self.assertFalse((self.demo / ".inkrelay-id").exists())


if __name__ == "__main__":
    unittest.main()
