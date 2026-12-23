"""Restricted document access and local commands for a single shared folder."""

import codecs
import os
import re
import stat
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SOURCE_EXTENSIONS = {".md", ".txt", ".csv", ".tsv", ".json"}
SOURCE_LIMIT = 64 * 1024
SOURCE_TOTAL_LIMIT = 128 * 1024
SOURCE_COUNT_LIMIT = 6
SCAN_LIMIT = 2048
MAX_DEPTH = 8
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

# Recognize explicit citations first. A path must never be reinterpreted as
# just its basename if the directory is missing or inaccessible.
FILE_LINE = re.compile(
    r"^[ \t]*(?:读取文件|引用文件|文件|附件|read file|file)[：:](.+)$",
    re.M | re.I,
)
FILE_QUOTES = re.compile(r'`([^`\r\n]+)`|“([^”\r\n]+)”|"([^"\r\n]+)"|《([^》\r\n]+)》')
FILE_SUFFIX = re.compile(r"\.[a-z0-9]{1,10}$", re.I)
TEXT_SUFFIX = re.compile(r"\.(?:md|txt|csv|tsv|json)(?![a-z0-9_./\\-])", re.I)
FILE_INTENT = re.compile(
    r"文件|附件|读取|阅读|查看|打开|根据|基于|总结|综述|概括|整理|分析|比对|对比|摘要|改写|润色"
    r"|\b(?:read|summari[sz]e|review)\b", re.I,
)
COMPONENT = r"""[^\s/\\:<>"“”'‘’`|?*\[\](){}（）,，。；！、]+"""
BARE_PATH = re.compile(
    rf"(?<![\w./\\:@-])((?:[/\\]{{1,3}})?(?:{COMPONENT}[/\\])+"
    rf"{COMPONENT}?{TEXT_SUFFIX.pattern})", re.I,
)


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _valid_part(name: str) -> bool:
    return (
        bool(name) and not name.startswith(".") and name == name.strip()
        and not re.search(r"[:/\\\x00-\x1f\x7f\ud800-\udfff]", name)
    )


def _parts(name: str) -> list:
    segments = name.split("/")
    if (len(name) > 512 or len(segments) > MAX_DEPTH + 1
            or not all(map(_valid_part, segments))):
        raise ValueError("请使用共享目录中的相对路径，不含隐藏目录、盘符或上级目录。")
    if _fold(segments[-1]) == "prompt.md":
        raise ValueError("收件箱不能作为附件引用。")
    return segments


@contextmanager
def _directory(root: Path, segments=()) -> Iterator[int]:
    # Pin each component before looking up the next one. Checking resolve()
    # before a normal open would let a changed link escape the share.
    directory = os.open(root, DIR_FLAGS)
    try:
        for segment in segments:
            child = os.open(segment, DIR_FLAGS, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


def _regular(info) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _paths(root: Path) -> list:
    paths = []
    visited = 0

    def scan(directory, prefix, depth):
        nonlocal visited
        with os.scandir(directory) as entries:
            for entry in entries:
                visited += 1
                if visited > SCAN_LIMIT:
                    raise ValueError(f"目录超过 {SCAN_LIMIT} 项，请缩小共享范围。")
                name = entry.name
                path = prefix + name
                if not _valid_part(name) or len(path) > 512:
                    continue
                if entry.is_dir(follow_symlinks=False) and depth < MAX_DEPTH:
                    child = os.open(name, DIR_FLAGS, dir_fd=directory)
                    try:
                        scan(child, path + "/", depth + 1)
                    finally:
                        os.close(child)
                elif (_fold(name) != "prompt.md" and Path(name).suffix.lower() in SOURCE_EXTENSIONS
                      and _regular(entry.stat(follow_symlinks=False))):
                    paths.append(path)

    with _directory(root) as directory:
        scan(directory, "", 0)
    return sorted(paths, key=lambda path: (path.count("/"), _fold(path), path))


def _citations(message: str, paths: list) -> list:
    names = []
    masked = list(message)

    def take(match, name):
        names.append(name)
        masked[match.start():match.end()] = " " * len(match[0])

    intent = bool(FILE_INTENT.search(message))
    stems = {_fold(Path(path).stem) for path in paths} if intent else set()
    for match in FILE_LINE.finditer(message):
        take(match, match[1].strip().strip('`"“”《》'))
    for match in FILE_QUOTES.finditer("".join(masked)):
        name = next(group for group in match.groups() if group)
        if FILE_SUFFIX.search(name) or _fold(name) in stems:
            take(match, name)
    for match in BARE_PATH.finditer("".join(masked)):
        name = match[1].replace("\\", "/")
        if name not in paths:
            name = re.sub(r"^(?:请)?(?:根据|总结|读取|阅读|查看|打开|基于|分析|整理)(?:一下)?", "", name)
        take(match, name)

    # Prefer the longest matching name, e.g. "meeting notes" over "notes".
    remaining = _fold("".join(masked))
    candidates = {}
    for path in paths:
        file = Path(path)
        candidates[_fold(file.name)] = file.name
    for key in sorted(candidates, key=lambda item: (-len(item), item)):
        if key not in remaining:
            continue
        match = re.search(r"(?<![a-z0-9_./\\-])" + re.escape(key) + r"(?![a-z0-9_./\\-])", remaining)
        if match:
            names.append(candidates[key])
            remaining = remaining[:match.start()] + " " * len(key) + remaining[match.end():]

    # Do not silently send an ungrounded prompt when a named source is absent.
    for token in re.finditer(r"(?<![\w./\\-])[\w.-]+" + TEXT_SUFFIX.pattern, remaining, re.I):
        bare = re.sub(r"^(?:请)?(?:根据|总结|读取|阅读|查看|打开|基于|分析|整理)(?:一下)?", "", token[0])
        names.append(bare)

    spare = remaining.strip()
    if not names and FILE_SUFFIX.search(spare) and not re.search(r"\s", spare):
        names.append(spare)
    return list(dict.fromkeys(name.replace("\\", "/").strip() for name in names))


def _resolve(name: str, paths: list) -> str:
    _parts(name)
    if "/" in name:
        return name
    key = _fold(name)
    matches = [path for path in paths if _fold(Path(path).name) == key]
    if not matches and not Path(name).suffix:
        matches = [path for path in paths if _fold(Path(path).stem) == key]
    if len(matches) > 1:
        raise ValueError("文件名有多个匹配，请指定相对路径。" + "、".join(matches[:8]))
    return matches[0] if matches else name


def _read_bytes(directory: int, name: str, limit: int) -> bytes:
    fd = os.open(name, READ_FLAGS, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        if not _regular(os.fstat(stream.fileno())):
            raise ValueError("仅支持无硬链接的普通文件。")
        return stream.read(limit + 1)


def _read_source(root: Path, name: str, limit: int) -> tuple:
    parts = _parts(name)
    if Path(name).suffix.lower() not in SOURCE_EXTENSIONS:
        raise ValueError("支持 Markdown、TXT、CSV、TSV 和 JSON 文本。")
    with _directory(root, parts[:-1]) as directory:
        raw = _read_bytes(directory, parts[-1], limit)
    truncated = len(raw) > limit
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    text = decoder.decode(raw[:limit], final=not truncated)
    if "\x00" in text:
        raise ValueError("文件含有二进制内容。")
    return {"name": name, "text": text, "truncated": truncated}, min(len(raw), limit)


def sources_for(message: str, root: Path) -> list:
    """Return requested attachments and explicit errors within a byte budget."""
    scan = FILE_INTENT.search(message) or TEXT_SUFFIX.search(message) or FILE_LINE.search(message)
    paths = _paths(root) if scan else []
    names = _citations(message, paths)
    files = []
    resolved = set()
    remaining = SOURCE_TOTAL_LIMIT
    for name in names[:SOURCE_COUNT_LIMIT]:
        try:
            path = _resolve(name, paths)
            if path in resolved:
                continue
            if not remaining:
                raise ValueError("已达到单条消息的附件字节上限。")
            resolved.add(path)
            data, used = _read_source(root, path, min(SOURCE_LIMIT, remaining))
            remaining -= used
        except UnicodeDecodeError:
            data = {"name": name, "error": "文件不是有效的 UTF-8 文本。"}
        except FileNotFoundError:
            data = {"name": name, "error": "共享目录中找不到这个文件。"}
        except OSError:
            data = {"name": name, "error": "无法读取该路径，请检查权限和链接。"}
        except ValueError as error:
            data = {"name": name, "error": str(error)}
        files.append(data)
    if len(names) > SOURCE_COUNT_LIMIT:
        files.append({"name": names[SOURCE_COUNT_LIMIT], "error": f"每条消息最多引用 {SOURCE_COUNT_LIMIT} 个文件。"})
    return files


# Only the user's current message can request a local action.
NAME_TOKEN = r'(`[^`\n]+`|“[^”\n]+”|"[^"\n]+"|[^\s，。；,;：:!！]+)'
SAVE = re.compile(
    r"(?:^|[，,；;。\s]|并)(?:请)?(?:将结果)?(?:另存为|保存为|存为|保存到|写入到?)\s*"
    + NAME_TOKEN + r"[。！!\s]*$"
)
CREATE = re.compile(
    r"^(?:请)?(?:新建|创建|写入)\s*" + NAME_TOKEN + r"(?:\s*[，,：:])?\s*内容(?:为|是)?[：:]?\s*"
)
RESERVED = {
    "prompt", "promt", "agents", "con", "prn", "aux", "nul", "clock$",
    *(f"{p}{i}" for p in ("com", "lpt") for i in "123456789¹²³"),
}


def validate_name(name: str, webpage: bool = False) -> str:
    suffix = r"html" if webpage else r"(?:md|txt)"
    if (not isinstance(name, str) or not re.fullmatch(r"[\w\- ()（）·]{1,90}\." + suffix, name, re.I)
            or name.split(".")[0].strip().casefold() in RESERVED
            or name != name.strip() or name.split(".")[0].endswith(" ")):
        expected = ".html" if webpage else ".md 或 .txt"
        raise ValueError(f"请使用共享根目录下的简短 {expected} 文件名。")
    if len(os.fsencode(name)) > 240:
        raise ValueError("文件名过长，请缩短标题。")
    return name


def document_request(message: str):
    """Identify a literal new file or a task with an explicit save target."""
    literal = CREATE.match(message)
    if literal:
        body = message[literal.end():]
        if not body.strip():
            raise ValueError("请在「内容为」后写下要保存的文字。")
        return validate_name(literal[1].strip('`"“”')), "", body
    save = SAVE.search(message)
    if save:
        task = message[:save.start()].strip(" ，,。；;\n")
        return validate_name(save[1].strip('`"“”')), task or "请返回上一轮答复中要保存的正文。", None
    return None


def workspace_command(message: str, root: Path):
    """Handle allowlisted queries locally, without invoking a shell."""
    prefix = re.match(r"^(?:请)?(?:运行|执行)(?:命令)?\s*[：:]?\s*", message.strip())
    command = message.strip()[prefix.end():].strip() if prefix else message.strip()
    if command.startswith("`") and command.endswith("`"):
        command = command[1:-1]
    if command in ("pwd", "显示工作目录"):
        return "/"  # Expose only the logical root, never the host account path.
    if command in ("ls", "列出文件", "列出共享文件", "列出共享文件夹中的文件"):
        paths = _paths(root)
        return "可读取的文档（含子目录）\n" + "\n".join(paths) if paths else "共享目录中没有可读取的文档。"
    count = re.fullmatch(r"(?:wc -m\s+|统计字数\s*[：:]?\s*)(.+)", command)
    if count:
        name = count[1].strip().strip('`“”"《》').replace("\\", "/")
        path = _resolve(name, _paths(root))
        item, _ = _read_source(root, path, SOURCE_LIMIT)
        if item["truncated"]:
            raise ValueError("文件超过单次读取上限，无法给出全文字符数。")
        return f'{path} 共 {len(item["text"])} 个字符（含空格和换行）。'
    if prefix:
        raise ValueError("此收件箱仅支持 pwd、ls 和 wc -m 文件名。")
    return None


def publish_document(root: Path, name: str, body: str) -> str:
    """Create once, allowing an idempotent retry of an identical document."""
    validate_name(name, isinstance(name, str) and name.lower().endswith(".html"))
    if not isinstance(body, str) or not body.strip() or len(body.encode("utf-8")) > SOURCE_LIMIT:
        raise ValueError("文稿为空或超过 64 KiB。")
    data = body.encode("utf-8")
    with _directory(root) as directory:
        try:
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
            fd = os.open(name, flags, 0o660, dir_fd=directory)
        except FileExistsError:
            try:
                existing = _read_bytes(directory, name, len(data))
            except (OSError, ValueError):
                raise FileExistsError(name) from None
            if existing != data:
                raise FileExistsError(name)
            return f"已确认「{name}」中有本次请求的完整正文。"
        with os.fdopen(fd, "wb") as stream:
            if stream.write(data) != len(data):
                raise OSError("incomplete write")
            stream.flush()
            os.fsync(stream.fileno())
        if _read_bytes(directory, name, len(data)) != data:
            raise OSError("document changed before verification")
    return f"已保存「{name}」（{len(body)} 个字符）。"
