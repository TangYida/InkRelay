"""Keep the journal private. Only the inbox and its random marker are shared."""
import fcntl
import hashlib
import json
import os
import stat
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from .files import READ_FLAGS, DIR_FLAGS

MAX_BYTES = 1024 * 1024
MARKER = ".inkrelay-id"
INBOX = "prompt.md"


class Paused(Exception):
    """The shared file is not currently safe to process."""


def _check_regular(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Paused("仅支持单一链接的普通文件。请检查收件箱及标记。")
    return info


def _read(fd, limit):
    _check_regular(fd)
    with os.fdopen(os.dup(fd), "rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise Paused("收件箱或标记过大。请归档旧记录并清空 prompt.md。")
    return raw


def _read_at(directory, name, limit):
    descriptor = os.open(name, READ_FLAGS, dir_fd=directory)
    try:
        return _read(descriptor, limit)
    finally:
        os.close(descriptor)


def _create(directory, name, data):
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(name, flags, 0o660, dir_fd=directory), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def normalized(raw):
    # Editors on different platforms may change the BOM and newline convention.
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise Paused("请使用 UTF-8 纯文本保存 prompt.md。") from None
    if "\x00" in text or "\r" in text:
        raise Paused("收件箱应为 UTF-8 文本，换行请使用 LF 或 CRLF。")
    return text


def _new_state(marker):
    return dict(version=1, marker=marker, seen="", queued="", history=[],
                backend=None, context=None, pending=None)


def _valid_state(state):
    def fields(item, *names):
        return isinstance(item, dict) and all(isinstance(item.get(k), str) for k in names)

    if not fields(state, "seen", "queued") or state["backend"] not in (None, "demo", "codex", "openai"):
        return False
    if state["context"] is not None and not isinstance(state["context"], str):
        return False
    if not isinstance(state["history"], list) or not all(
            fields(turn, "user", "assistant") for turn in state["history"]):
        return False
    job = state["pending"]
    if job is None:
        return True
    if not fields(job, "key", "message", "marked", "backend", "context"):
        return False
    if "result" in job:
        result = job["result"]
        if not fields(result, "answer") or not isinstance(result["remember"], bool):
            return False
        if result["document"] is not None and not fields(result["document"], "name", "body"):
            return False
    if "reply" in job and ("result" not in job or not fields(job, "reply")):
        return False
    return "planned" not in job or fields(job, "reply", "planned", "queued")


class Storage:
    def __init__(self, root: Path, base: Path, require_mount=False):
        if root.is_symlink():
            raise Paused("收件箱目录不能是符号链接。")
        self.root = root.expanduser().resolve()
        self.base = base.expanduser().resolve()
        if (self.base == self.root or self.root in self.base.parents
                or self.base in self.root.parents):
            raise Paused("请把私有状态目录和共享目录分开放置。")
        key = hashlib.sha256(os.fsencode(self.root)).hexdigest()[:24]
        self.private = self.base / key
        self.path = self.private / "journal.json"
        self.require_mount = require_mount
        self.marker = None

    @contextmanager
    def lock(self):
        self.private.mkdir(parents=True, mode=0o700, exist_ok=True)
        info = self.private.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise Paused("私有状态目录应由当前用户独占，权限为 0700。")
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(self.private / "lock", flags, 0o600), "rb+") as stream:
            _check_regular(stream.fileno())
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Paused("此收件箱已有本地处理进程。") from None
            yield

    @contextmanager
    def directory(self, initializing=False):
        if self.require_mount and not os.path.ismount(self.root):
            raise Paused("共享卷未挂载，请重新连接原来的挂载点。")
        directory = os.open(self.root, DIR_FLAGS)
        try:
            if not initializing:
                if not self.marker or _read_at(directory, MARKER, 64) != self.marker.encode():
                    raise Paused("共享目录标记不符，请核对挂载位置。")
            yield directory
        finally:
            os.close(directory)

    def initialize(self):
        if self.path.exists():
            self.load()
            self.snapshot()
            return False
        if not self.require_mount:
            self.root.mkdir(parents=True, mode=0o770, exist_ok=True)
        with self.directory(initializing=True) as directory:
            if any(name not in (".DS_Store", "Thumbs.db") for name in os.listdir(directory)):
                raise Paused("首次初始化需要专用空目录，已有文件不会被替换。")
            marker = uuid.uuid4().hex
            _create(directory, MARKER, marker.encode())
            _create(directory, INBOX, b"")
            self.save(_new_state(marker))
            self.marker = marker
        return True

    def load(self):
        if not self.path.is_file():
            raise Paused("本机找不到此路径的记录，请先对新目录执行 init，或核对原路径和状态目录。")
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state["version"] != 1 or uuid.UUID(state["marker"]).hex != state["marker"]:
                raise ValueError
            if not _valid_state(state):
                raise ValueError
            self.marker = state["marker"]
        except (ValueError, TypeError, KeyError, AttributeError):
            raise Paused("本机状态文件损坏或版本不兼容，请从备份恢复。") from None
        return state

    def save(self, state):
        fd, temporary = tempfile.mkstemp(dir=self.private)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(state, stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def snapshot(self):
        with self.directory() as directory:
            return _read_at(directory, INBOX, MAX_BYTES)

    def append(self, expected, text):
        """Optimistic check. SMB editors do not all honour advisory locks."""
        payload = text.replace("\n", "\r\n") if b"\r\n" in expected else text
        data = payload.encode("utf-8")
        if len(expected) + len(data) > MAX_BYTES:
            raise Paused("追加将超过 1 MiB，请先归档并清空 prompt.md。")
        flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        with self.directory() as directory:
            fd = os.open(INBOX, flags, dir_fd=directory)
            try:
                if _read(fd, MAX_BYTES) != expected:
                    return False
                if not os.path.samestat(os.fstat(fd), os.stat(
                        INBOX, dir_fd=directory, follow_symlinks=False)):
                    return False
                if os.write(fd, data) != len(data):
                    raise Paused("写入不完整，请核对共享文件。")
                os.fsync(fd)
                if not _read_at(directory, INBOX, MAX_BYTES).startswith(expected + data):
                    raise Paused("写回时文件发生变化，请核对收件箱。")
                return True
            finally:
                os.close(fd)
