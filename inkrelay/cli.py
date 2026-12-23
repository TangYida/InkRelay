"""Local commands for the processing computer."""
import argparse
import math
import os
from pathlib import Path
import sys
import time

from . import __version__


def parser():
    command = argparse.ArgumentParser(prog="inkrelay", description="在共享目录用 Markdown 与模型协作")
    command.add_argument("--version", action="version", version=f"InkRelay {__version__}")
    modes = command.add_subparsers(dest="mode", required=True)
    modes.add_parser("demo", help="在临时目录完成五步离线演示")
    for name, help_text in [
        ("start", "准备收件箱并启动聊天和监听，默认使用本机 Codex"),
        ("init", "在专用空目录新建收件箱"),
        ("doctor", "核对本机状态、目录和后端配置，不发起推理"),
        ("watch", "处理 prompt.md 末尾的新请求"),
        ("ui", "打开本机聊天界面，处理请求仍需运行 watch"),
    ]:
        sub = modes.add_parser(name, help=help_text)
        if name == "start":
            sub.add_argument("folder", nargs="?", type=Path, help="已有收件箱或新的空目录，默认 ~/InkRelay-Inbox")
            backend = sub.add_mutually_exclusive_group()
            backend.add_argument("--backend", choices=["codex", "openai", "demo"], default="codex")
            backend.add_argument("--demo", action="store_const", const="demo", dest="backend",
                                 help="离线回显，不调用模型，默认目录 ~/InkRelay-Demo")
            sub.add_argument("--cli", action="store_true", help="在终端对话，不打开浏览器和监听端口")
            sub.set_defaults(once=False)
        else:
            sub.add_argument("folder", type=Path, help="专用共享目录")
        sub.add_argument("--state-dir", type=Path, default=os.environ.get(
            "INKRELAY_STATE_DIR", "~/.local/state/inkrelay"), help="私有状态根目录")
        sub.add_argument("--require-mount", action="store_true", help="仅处理已挂载卷的根目录")
        if name in ("doctor", "watch"):
            sub.add_argument("--backend", choices=["demo", "openai", "codex"],
                             default="demo", help="默认 demo，不调用模型")
        if name in ("start", "ui"):
            sub.add_argument("--port", type=int, default=0, help="本机端口，默认自动选择")
            sub.add_argument("--no-open", action="store_true", help="只打印地址，不自动打开浏览器")
        if name == "watch":
            sub.add_argument("--once", action="store_true", help="读两次并处理至多一条消息")
        if name in ("start", "watch"):
            sub.add_argument("--interval", type=float, default=1.5, help="轮询间隔秒数，默认 1.5")
            sub.add_argument("--web-host", action="append", default=[], metavar="DOMAIN",
                             help="仅允许网页任务读取此 HTTPS 域名，可重复")
    return command


def _diagnose(store, args):
    from .storage import normalized, INBOX, MAX_BYTES
    state = store.load()
    raw = store.snapshot()
    normalized(raw)
    if not (os.access(store.root / INBOX, os.R_OK | os.W_OK) and os.access(store.root, os.W_OK)):
        raise RuntimeError("请核对收件箱文件和目录的读写权限。")
    print(f"处理端    {sys.platform} · Python {sys.version.split()[0]}")
    print(f"共享目录  {store.root} · 目录标记匹配")
    print(f"收件箱    {len(raw)} / {MAX_BYTES} 字节 · UTF-8")
    print(f"私有状态  {store.private}")
    print(f"待处理    {'有未完成的任务' if state['pending'] or state['queued'] else '无已登记任务'}")
    print(f"后端      {args.backend} · 本地配置检查通过，未验证登录、模型或网络")


def _validate_watch(args):
    if not math.isfinite(args.interval) or not 0.1 <= args.interval <= 3600:
        raise RuntimeError("--interval 应在 0.1 至 3600 秒之间。")
    if args.backend == "demo" and args.web_host:
        raise RuntimeError("离线演示不允许访问网页。请使用其他后端。")


def _watch(store, args, respond):
    from .watcher import Watcher
    from .storage import Paused
    watcher = Watcher(store, respond, args.backend, tuple(args.web_host))
    if args.once:
        watcher.tick()
        time.sleep(args.interval)
        status = watcher.tick()
        print(status)
        return 3 if status in ("等待文件稳定", "文件有变化，稍后重试") else 0
    print(f"InkRelay · {args.backend} · 正在监听 {store.root / 'prompt.md'} · Ctrl+C 停止",
          flush=True)
    previous_error = None
    while True:
        try:
            status = watcher.tick()
            if previous_error:
                print("收件箱已恢复。", flush=True)
            if status not in ("空闲", "等待文件稳定"):
                print(status, flush=True)
            previous_error = None
        except (OSError, Paused) as exc:
            warning = _reason(exc)
            if warning != previous_error:
                print("已暂停 · " + warning, file=sys.stderr, flush=True)
            previous_error = warning
            watcher.observed = None
            watcher.state = store.load()
        time.sleep(args.interval)


def _reason(exc):
    if isinstance(exc, OSError):
        return f"文件访问失败（{exc.errno}）。请检查目录、挂载、标记及读写权限。"
    return str(exc)


def main(argv=None):
    args = parser().parse_args(argv)
    if os.name != "posix":
        print("处理端需要 macOS 或 Linux。Windows 可通过共享文件夹提交任务。", file=sys.stderr)
        return 2
    from .storage import Storage, Paused
    from .models import build_responder
    try:
        if args.mode == "demo":
            from .demo import run_demo
            return run_demo()
        if args.mode in ("watch", "start"):
            _validate_watch(args)
        if args.mode == "start":
            from .start import launch
            return launch(args, _watch)
        store = Storage(args.folder, args.state_dir, args.require_mount)
        if args.mode == "ui":
            from .ui import serve
            return serve(store, args.port, args.no_open)
        with store.lock():
            if args.mode == "init":
                new = store.initialize()
                print(("已创建 " if new else "已核对 ") + str(store.root / "prompt.md"))
                return 0
            respond = build_responder(args.backend, store.private)
            if args.mode == "doctor":
                _diagnose(store, args)
                return 0
            return _watch(store, args, respond)
    except KeyboardInterrupt:
        print("\n已停止。")
        return 130
    except (OSError, RuntimeError, Paused) as exc:
        print("InkRelay · " + _reason(exc), file=sys.stderr)
        return 2
