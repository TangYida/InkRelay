"""No real connections, system dialogs, subprocesses or mount changes."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
import unittest
from unittest.mock import call, Mock, patch

from inkrelay import mount


class MountTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(redirect_stderr(StringIO()))
        stack.enter_context(redirect_stdout(StringIO()))
        stack.enter_context(patch.object(mount.sys, "platform", "darwin"))
        self.run = stack.enter_context(patch.object(mount.subprocess, "run"))
        self.start = stack.enter_context(patch.object(mount.os, "execl"))
        self.access = stack.enter_context(patch.object(mount.os, "access", return_value=True))
        self.ismount = stack.enter_context(patch.object(mount.os.path, "ismount", return_value=True))
        stack.enter_context(patch.object(mount.time, "sleep"))
        self.clock = stack.enter_context(patch.object(mount.time, "monotonic", side_effect=[0, 1, 91]))

    def test_exact_share_reused_even_when_mount_point_is_renamed(self):
        self.run.return_value.stdout = (
            "//user@elsewhere/Inbox on /Volumes/Inbox (smbfs, nodev)\n"
            "//user@office/Inbox on /Volumes/Local (apfs, nodev)\n"
            "//user@office/Other on /Volumes/Other (smbfs, nodev)\n"
            "//DOMAIN;name@OFFICE/Inbox on /Volumes/Inbox-1 (smbfs, mounted by me)\n"
        ).encode()
        mount.main([r"\\office\Inbox"])
        self.run.assert_called_once_with(["/sbin/mount"], capture_output=True, check=True)
        self.start.assert_called_once_with("/bin/sh", "sh", str(mount.START), "/Volumes/Inbox-1",
                                           "--require-mount")

    def test_asks_system_to_connect_and_waits_for_mount(self):
        self.run.side_effect = [Mock(stdout=b""), Mock(), Mock(stdout=(
            "//me@100.80.12.34/%E8%B5%84%E6%96%99%20A on /Volumes/资料 A (smbfs, nodev)\n"
        ).encode())]
        with patch("builtins.input", return_value="smb://100.80.12.34/资料 A"):
            mount.main([])
        self.assertEqual(self.run.call_args_list[1], call(
            ["/usr/bin/open", "smb://100.80.12.34/%E8%B5%84%E6%96%99%20A"], check=True))
        self.start.assert_called_once_with("/bin/sh", "sh", str(mount.START), "/Volumes/资料 A",
                                           "--require-mount")

    def test_reject_credentials_and_non_share_urls(self):
        for url in ["smb://a:b@pc/A", "smb://a@pc/A", "file:///tmp/A", "smb://pc",
                    "smb://pc/../A", "smb://pc/%2e%2e", "smb://pc/A%2fB", "smb://pc/%ff"]:
            with self.subTest(url=url):
                self.assertEqual(mount.main([url]), 2)
        self.run.assert_not_called()
        self.start.assert_not_called()

    def test_stale_path_cancel_or_readonly_cannot_launch(self):
        self.run.return_value.stdout = b"//user@pc/Inbox on /Volumes/Inbox (smbfs, nodev)\n"
        self.ismount.return_value = False
        self.assertEqual(mount.main(["smb://pc/Inbox"]), 2)
        self.ismount.return_value = True
        self.access.return_value = False
        self.assertEqual(mount.main(["smb://pc/Inbox"]), 2)
        self.run.return_value.stdout *= 2
        self.assertEqual(mount.main(["smb://pc/Inbox"]), 2)
        self.start.assert_not_called()
