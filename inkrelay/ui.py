"""Optional loopback client. Only watch processes requests and writes the journal."""
from copy import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
import webbrowser

from .files import _paths
from .storage import MAX_BYTES, Paused, normalized
from .tasks import INPUT_LIMIT
from .watcher import RESERVE

CHANGED = "收件箱已更新，请核对最新对话后再发送。"


def _version(raw):
    return hashlib.sha256(raw).hexdigest()


def read_inbox(store):
    raw = store.snapshot()
    return dict(name=store.root.name, text=normalized(raw), version=_version(raw), size=len(raw))


def submit(store, data):
    if (not isinstance(data, dict) or not isinstance(data.get("version"), str)
            or not isinstance(data.get("message"), str)):
        raise ValueError("需要提供收件箱版本和消息正文。")
    message = data["message"].replace("\r\n", "\n")
    if "\x00" in message or "\r" in message or not message.strip():
        raise ValueError("请输入有效的非空文本。")
    if len(message) > INPUT_LIMIT:
        raise ValueError(f"消息最多 {INPUT_LIMIT} 字，请分段发送。")

    raw = store.snapshot()
    if data["version"] != _version(raw):
        raise Paused(CHANGED)
    text = normalized(raw)
    # Read the latest journal without changing this UI's pinned directory marker.
    state = copy(store).load()
    if state["marker"] != store.marker:
        raise Paused("收件箱标记已更改，请核对目录。")
    if state["pending"] or state["queued"] or text.rstrip() != state["seen"].rstrip():
        raise Paused("收件箱还有未确认的变更，请等待 watch 处理后再发送。")

    prefix = ""
    if text and not text.endswith("\n\n"):
        prefix = "\n" if text.endswith("\n") else "\n\n"
    addition = prefix + message.strip() + "\n"
    extra = addition.count("\n") if b"\r\n" in raw else 0
    if len(raw) + len(addition.encode("utf-8")) + extra > MAX_BYTES - RESERVE:
        raise Paused("剩余空间不足，请先归档并清空 prompt.md。")
    if not store.append(raw, addition):
        raise Paused(CHANGED)
    return read_inbox(store)


class ChatServer(ThreadingHTTPServer):
    def __init__(self, store, port=0):
        if not 0 <= port <= 65535:
            raise RuntimeError("端口应在 0 至 65535 之间。")
        store.load()
        read_inbox(store)
        self.store = store
        self.write_lock = threading.Lock()
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), _Handler)
        self.host = "127.0.0.1" + (f":{self.server_port}" if self.server_port != 80 else "")
        self.url = f"http://{self.host}/#{self.token}"


class _Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass  # No access logs, including browser-supplied paths.

    def _reply(self, status, data):
        html = isinstance(data, bytes)
        payload = data if html else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def _body(self):
        if (self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding")
                or len(self.headers.get_all("Content-Length", [])) != 1):
            raise ValueError("请发送 JSON 格式的消息。")
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 256 * 1024:
                raise ValueError
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            return json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise ValueError("消息格式或长度无效。") from None

    def do_GET(self):
        server = self.server
        if (self.headers.get_all("Host") != [server.host]
                or self.headers.get_all("Origin") not in (None, ["http://" + server.host])):
            return self._reply(403, {"error": "仅限本机页面访问。"})
        route = self.command, self.path
        try:
            if route == ("GET", "/"):
                return self._reply(200, Path(__file__).with_name("chat.html").read_bytes())
            if self.headers.get_all("X-InkRelay") != [server.token]:
                return self._reply(403, {"error": "请从终端重新打开完整的界面地址。"})
            if route == ("GET", "/api/inbox"):
                result = read_inbox(server.store)
            elif route == ("GET", "/api/files"):
                with server.store.directory():
                    result = {"files": _paths(server.store.root)}
            elif route == ("POST", "/api/send"):
                data = self._body()
                with server.write_lock:
                    result = submit(server.store, data)
            else:
                return self._reply(404, {"error": "未找到该操作。"})
            self._reply(200, result)
        except Paused as exc:
            self._reply(409, {"error": str(exc)})
        except UnicodeError:
            self._reply(400, {"error": "请使用有效的 UTF-8 文本。"})
        except ValueError as exc:
            self._reply(400, {"error": str(exc)})
        except OSError:
            self._reply(503, {"error": "无法确认文件状态，请检查共享目录、挂载和读写权限。"})

    do_POST = do_GET


def open_chat(server, no_open):
    print(f"InkRelay · 本机聊天界面 {server.url}", flush=True)
    if not no_open:
        try:
            if webbrowser.open(server.url):
                return
        except (OSError, webbrowser.Error):
            pass
        print("请在本机浏览器打开上面的完整地址。", flush=True)


def serve(store, port, no_open, attached=False):
    with ChatServer(store, port) as server:
        if not attached:
            print("请同时运行 watch 处理请求。", flush=True)
        print("Ctrl+C 关闭界面服务。", flush=True)
        open_chat(server, no_open)
        server.serve_forever()
    return 0
