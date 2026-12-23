"""Connect a Mac to an existing Windows SMB share using the system login dialog."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
from urllib.parse import quote, unquote

START = Path(__file__).resolve().parent.parent / "Start.command"
USAGE = "请填写 Windows 共享地址，如 smb://100.80.12.34/Inbox。账号和密码只填在系统登录窗口。"


def _address(value):
    raw = value.strip()
    if raw.startswith("\\\\"):
        raw = "smb:" + raw.replace("\\", "/")
        unc = True
    else:
        unc = False
    match = re.fullmatch(r"smb://([a-z0-9][a-z0-9.-]*)/([^/?#]+)/?", raw, re.I | re.ASCII)
    if not match:
        raise ValueError(USAGE)
    host, label = match.groups()
    try:
        share = label if unc else unquote(label, errors="strict")
    except UnicodeDecodeError:
        raise ValueError(USAGE) from None
    if (share in (".", "..") or not share.strip() or share != share.strip()
            or re.search(r'[\x00-\x1f\x7f/\\:*?"<>|]', share)):
        raise ValueError(USAGE)
    return host, share


def _key(text):
    return unicodedata.normalize("NFC", text).casefold()


def _mounted(host, share):
    # Finder may pick /Volumes/Inbox-1. Trust the remote name and filesystem
    # reported by the OS, never a guessed local folder with the same basename.
    result = subprocess.run(["/sbin/mount"], capture_output=True, check=True)
    matches = []
    for line in os.fsdecode(result.stdout).splitlines():
        row = re.fullmatch(r"//([^/]+)/([^/]+?) on (/[^\n]+) \(smbfs(?:,.*)?\)", line)
        if not row:
            continue
        authority, name, path = row.groups()
        if (authority.rsplit("@", 1)[-1].lower() != host.lower()
                or _key(unquote(name)) != _key(share)):
            continue
        if os.path.ismount(path):
            matches.append(path)
    if len(matches) > 1:
        raise RuntimeError("这份共享已挂载多次。请在访达中弹出多余的卷，再打开 Mount.command。")
    return matches[0] if matches else None


def connect(address):
    host, share = _address(address)
    path = _mounted(host, share)
    if not path:
        print("请在访达中用 Windows 共享账号登录。等待最多 90 秒，按 Ctrl+C 取消。", flush=True)
        subprocess.run(["/usr/bin/open", "smb://" + host + "/" + quote(share, safe="")], check=True)
        deadline = time.monotonic() + 90
        while not path and time.monotonic() < deadline:
            time.sleep(1)
            path = _mounted(host, share)
    if not path:
        raise RuntimeError("没有找到对应的 SMB 卷。请核对地址、共享权限和登录状态，再试一次。")
    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise RuntimeError("无法读写此共享文件夹，请检查 Windows 共享账号的读写权限。")
    return path


def main(argv):
    try:
        if sys.platform != "darwin":
            raise RuntimeError("Mount.command 仅供 Mac 连接 Windows 的共享文件夹。")
        if len(argv) > 1:
            raise ValueError(USAGE)
        address = argv[0] if argv else input("Windows 共享地址（例如 smb://100.80.12.34/Inbox）\n> ")
        path = connect(address)
        print(f"已连接 {path}，正在启动 InkRelay。", flush=True)
        os.execl("/bin/sh", "sh", str(START), path, "--require-mount")
    except (KeyboardInterrupt, EOFError):
        print("\n已取消。")
        return 130
    except (OSError, subprocess.CalledProcessError):
        print("未能连接，请先在访达中检查 SMB 连接，并确认启动脚本在同一目录。", file=sys.stderr)
    except (ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
