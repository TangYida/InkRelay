"""One foreground process owns the watcher. The UI runs alongside it."""
from contextlib import ExitStack
from pathlib import Path
import os
import select
import sys
import threading
import time

from . import ui
from .models import build_responder
from .storage import INBOX, Paused, Storage, normalized
from .watcher import Watcher


def _terminal(store, args, respond):
    """Read a line at a time and keep polling the shared folder between turns."""
    watcher = Watcher(store, respond, args.backend, tuple(args.web_host))
    print("输入消息后按回车。输入 /exit 或按 Ctrl+D 退出。", flush=True)
    prompted = False
    while True:
        status = watcher.tick()
        if status.startswith("已回复 "):
            key = status.split()[-1]
            body = watcher.state["seen"].rsplit(f"**InkRelay · 回复** `{key}`\n\n", 1)[-1]
            body = body.removesuffix("\n\n---\n\n")
            # Keep terminal control sequences in shared content inert.
            safe = "".join(c for c in body if c.isprintable() or c in "\n\t")
            print(f"\nInkRelay › {safe}\n", flush=True)
            prompted = False
        if status not in ("空闲", "已清空上下文") and not status.startswith("已回复 "):
            time.sleep(args.interval)
            continue
        if watcher.state["queued"]:
            continue
        if not prompted:
            print("你 › ", end="", flush=True)
            prompted = True
        if sys.stdin.isatty() and not select.select([sys.stdin], [], [], args.interval)[0]:
            continue
        line = sys.stdin.readline()
        if not line or line.strip() == "/exit":
            return 0
        prompted = False
        if not line.strip():
            continue
        try:
            ui.submit(store, {"version": ui.read_inbox(store)["version"], "message": line.strip()})
        except (ValueError, Paused) as exc:
            print(f"消息未发送。{exc}", file=sys.stderr)


def _chat(store, args, respond, watch):
    # Run the watcher on the main thread so Ctrl+C can interrupt a model call.
    try:
        server = ui.ChatServer(store, args.port)
    except OSError as exc:
        if isinstance(exc, PermissionError) and sys.stdin.isatty() and not (args.port or args.no_open):
            print("当前环境不允许启动本机网页服务，已切换到终端聊天。", flush=True)
            return _terminal(store, args, respond)
        raise RuntimeError(f"本机聊天服务无法启动（{exc.errno}）。请检查端口，或加 --cli 在终端对话。") from exc
    with server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            ui.open_chat(server, args.no_open)
            return watch(store, args, respond)
        finally:
            server.shutdown()
            thread.join()


def launch(args, watch):
    if args.cli and (args.port or args.no_open):
        raise RuntimeError("--cli 不启动网页服务，请去掉 --port 和 --no-open。")
    if args.require_mount and not args.folder:
        raise RuntimeError("请指定已挂载的共享卷，例如 /Volumes/Inbox。")
    folder = args.folder or Path.home() / ("InkRelay-Demo" if args.backend == "demo" else "InkRelay-Inbox")
    store = Storage(folder.expanduser(), args.state_dir, args.require_mount)
    with ExitStack() as stack:
        try:
            stack.enter_context(store.lock())
        except Paused as exc:
            # Only lock contention indicates an existing process. Never ignore
            # failed directory, permissions or file validation.
            if not isinstance(exc.__context__, BlockingIOError):
                raise
            if args.backend == "demo" or args.cli:
                raise Paused("此收件箱已有进程在处理。请使用原窗口，或指定另一个空目录。") from None
            print("已有进程在处理这个收件箱。沿用它的模型设置，仅打开聊天界面。", flush=True)
            return ui.serve(store, args.port, args.no_open, attached=True)

        respond = build_responder(args.backend, store.private)
        new = store.initialize()
        normalized(store.snapshot())
        if not (os.access(store.root / INBOX, os.R_OK | os.W_OK) and os.access(store.root, os.W_OK)):
            raise Paused("请检查收件箱和 prompt.md 的读写权限。")
        print(f"InkRelay · {args.backend} · {'已创建' if new else '已打开'} {store.root}", flush=True)
        if args.cli:
            return _terminal(store, args, respond)
        return _chat(store, args, respond, watch)
