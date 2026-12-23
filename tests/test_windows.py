"""Check the Windows shortcut without touching network drives or credentials."""
from pathlib import Path
import os
import shutil
import subprocess
import unittest


CMD = Path(__file__).resolve().parents[1] / "Connect.cmd"
POWERSHELL = shutil.which("powershell.exe") or shutil.which("pwsh")


class ConnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = CMD.read_bytes()
        command = cls.raw.decode("utf-8").split("-Command ^\r\n", 1)[1]
        cls.lines = command.split("\r\nset ", 1)[0].split("\r\n")
        cls.script = " ".join(line.strip().removesuffix(" ^")[1:-1] for line in cls.lines)

    def test_batch_quoting_and_console_input(self):
        self.assertNotIn(b"\n", self.raw.replace(b"\r\n", b""))
        self.assertLess(len(self.raw), 8000)
        for i, line in enumerate(self.lines):
            continuation = r" \^" if i < len(self.lines) - 1 else ""
            self.assertRegex(line, r'^  "[^"%]+"' + continuation + "$")
        self.assertIn("Find-InboxDrive $share", self.script)
        self.assertIn("use '*' $share '*' ('/user:' + $account) '/persistent:no'", self.script)
        self.assertNotRegex(self.raw.decode().lower(), r"/delete|/savecred|-executionpolicy|invoke-expression")
        self.assertLess(self.script.index("'.inkrelay-id'"), self.script.index("Start-Process"))

    @unittest.skipUnless(POWERSHELL, "PowerShell is required for the Windows parser")
    def test_parse_and_resolve_addresses_without_connecting(self):
        # Parse the whole command, but execute only its pure address checks.
        start = self.script.index("$address = $env:")
        end = self.script.index("Write-Host ('InkRelay", start)
        validate = self.script[start:end]
        check = """
        $tokens = $null
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseInput(
            $env:SOURCE, [ref]$tokens, [ref]$errors)
        if ($errors.Count) { throw $errors }
        """ + validate + "\nWrite-Output $share"
        for address, share in [
            ("100.80.12.34", r"\\100.80.12.34\InkRelay-Inbox"),
            ("mac.local", r"\\mac.local\InkRelay-Inbox"),
            (r"\\Mac\InkRelay\Inbox", r"\\Mac\InkRelay"),
            (r"\\Mac\A B", r"\\Mac\A B"),
            (r"\\Mac\share\..", None),
            (r"\\Mac\share\a\b", None),
            (r"\\Mac\share\bad&command", None),
        ]:
            with self.subTest(address=address):
                result = subprocess.run(
                    [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", check],
                    env=dict(os.environ, SOURCE=self.script, INKRELAY_ADDRESS=address),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
                )
                if share is None:
                    self.assertNotEqual(result.returncode, 0)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.decode("ascii").strip(), share)
