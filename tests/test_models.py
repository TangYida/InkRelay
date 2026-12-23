"""All providers tested offline. No installed CLI, network or real login needed."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from inkrelay.models import build_responder, _NoRedirect, MAX_RESPONSE


class ModelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        environment = patch.dict(os.environ, {
            "INKRELAY_MODEL": "test-model",
            "INKRELAY_BASE_URL": "http://127.0.0.1:11434/v1/",
            "INKRELAY_API_KEY": "private-token",
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def test_demo(self):
        with patch("inkrelay.models.build_opener") as web, patch("subprocess.run") as cli:
            respond = build_responder("demo", self.root)
            self.assertIn("晚安", respond("晚安"))
            self.assertIn("1 轮", respond("复述", history=[{"user": "A", "assistant": "B"}]))
            page = json.loads(respond("欢迎", page=True))
            self.assertEqual(page["sections"][0]["text"], "欢迎")
            self.assertEqual(set(page), {"title", "intro", "sections"})
            web.assert_not_called()
            cli.assert_not_called()

    def test_service_identity_excludes_credentials(self):
        one = build_responder("openai", self.root).context_key
        os.environ["INKRELAY_API_KEY"] = "another-demo-key"
        self.assertEqual(one, build_responder("openai", self.root).context_key)
        os.environ["INKRELAY_BASE_URL"] = "https://example.org/v1"
        self.assertNotEqual(one, build_responder("openai", self.root).context_key)

    def test_invalid_config(self):
        with self.assertRaises(RuntimeError):
            build_responder("unknown", self.root)
        for url in ("", "http://example.com/v1", "http://localhost.bad/v1",
                    "http://localhost:bad", "https://name:private-token@example.com",
                    "https://example.com/v1?key=private-token", "https://host/#",
                    "http://localhost@outside", "file:///tmp/a", "http://127.0.0.1\\bad"):
            os.environ["INKRELAY_BASE_URL"] = url
            with self.subTest(url=url), self.assertRaises(RuntimeError) as caught:
                build_responder("openai", self.root)
            self.assertNotIn("private-token", str(caught.exception))
        os.environ["INKRELAY_BASE_URL"] = "https://example.com/v1"
        del os.environ["INKRELAY_MODEL"]
        with self.assertRaises(RuntimeError):
            build_responder("openai", self.root)

    @patch("inkrelay.models.build_opener")
    def test_chat(self, build):
        response = build.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"choices":[{"message":{"content":" OK "},"finish_reason":"stop"}]}'
        respond = build_responder("openai", self.root)
        history = [{"user": "A", "assistant": "B"}]
        files = [{"name": "notes.md", "text": "a", "truncated": False}]
        self.assertEqual(respond("你好", history=history, files=files, page=True), "OK")
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer private-token")
        payload = json.loads(request.data)
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["model"], "test-model")
        self.assertIn('"sections"', payload["messages"][0]["content"])
        self.assertEqual(json.loads(payload["messages"][1]["content"]),
                         {"history": history, "files": files, "message": "你好"})
        redirect = next(h for h in build.call_args.args if isinstance(h, _NoRedirect))
        self.assertIsNone(redirect.redirect_request(request, None, 302, "", {}, "https://other.test"))
        del os.environ["INKRELAY_API_KEY"]
        os.environ["INKRELAY_BASE_URL"] = "http://[::1]:11434/v1"
        build_responder("openai", self.root)("hi")
        self.assertIsNone(build.return_value.open.call_args.args[0].get_header("Authorization"))

    @patch("inkrelay.models.build_opener")
    def test_chat_rejects_unusable_results_and_redacts_errors(self, build):
        respond = build_responder("openai", self.root)
        response = build.return_value.open.return_value.__enter__.return_value
        response.status = 200
        for body in (b"", b"z" * (MAX_RESPONSE + 1), b'{"choices":[]}',
                     b'{"choices":[{"message":{"content":"x","tool_calls":[1]}}]}',
                     b'{"choices":[{"message":{"content":"x"},"finish_reason":"length"}]}'):
            response.read.return_value = body
            with self.assertRaises(RuntimeError):
                respond("private-prompt")
        build.return_value.open.side_effect = OSError("private-token private-prompt")
        with self.assertRaises(RuntimeError) as caught:
            respond("private-prompt")
        self.assertNotIn("private-", str(caught.exception))

    @patch("shutil.which", return_value="/mock/codex")
    @patch("subprocess.run")
    def test_codex_isolated(self, run, _):
        def inspect(args, **opts):
            for switch in ("--no-daemon", "--ignore-user-config", "--ephemeral",
                           "--no-read-memories", "--no-subagents", "project_doc_max_bytes=0"):
                self.assertIn(switch, args)
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            self.assertEqual(args[args.index("--web-search") + 1], "disabled")
            disabled = {args[i+1] for i, a in enumerate(args) if a == "--disable"}
            self.assertTrue({"shell_tool", "unified_exec", "apps", "plugins", "hooks"} <= disabled)
            self.assertNotIn("private-prompt", str(args))
            self.assertNotIn("INKRELAY_API_KEY", opts["env"])
            self.assertIn(b"private-prompt", opts["input"])
            self.assertEqual(Path(opts["cwd"]).parent, self.root)
            self.assertEqual(list(Path(opts["cwd"]).iterdir()), [])
            return Mock(stdout=(b'{"type":"thread.started"}\n{"type":"turn.started"}\n'
                                b'{"type":"item.completed","item":{"type":"agent_message","text":"Hi"}}\n'
                                b'{"type":"turn.completed"}\n'))

        run.side_effect = inspect
        self.assertEqual(build_responder("codex", self.root)("private-prompt"), "Hi")
        self.assertEqual(list(self.root.iterdir()), [])

    @patch("shutil.which", return_value="/mock/codex")
    @patch("subprocess.run")
    def test_codex_rejects_actions_and_incomplete_results(self, run, _):
        respond = build_responder("codex", self.root)
        text = b'{"type":"item.completed","item":{"type":"agent_message","text":"Hi"}}\n'
        command = b'{"type":"item.started","item":{"type":"command_execution"}}\n'
        done = b'{"type":"turn.completed"}\n'
        for result in [text, done, command + text + done, b"invalid", text + done + command]:
            run.return_value = Mock(stdout=result)
            with self.assertRaises(RuntimeError):
                respond("private-prompt")
        run.side_effect = subprocess.TimeoutExpired("private-prompt", 120)
        with self.assertRaises(RuntimeError) as caught:
            respond("private-prompt")
        self.assertNotIn("private-prompt", str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
