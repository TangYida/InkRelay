"""Run the real watcher with synthetic input and a deterministic responder."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .models import build_responder
from .storage import Storage, INBOX
from .watcher import Watcher


def run_demo():
    with TemporaryDirectory(prefix="inkrelay-demo-") as tmp:
        root = Path(tmp) / "Inbox"
        store = Storage(root, Path(tmp) / "private")
        with store.lock():
            store.initialize()
            watcher = Watcher(store, build_responder("demo", store.private))
            path = root / INBOX
            (root / "活动.txt").write_text("周六下午两点，图书馆一楼，限 20 人。", encoding="utf-8")
            print("InkRelay · 本地演示    不访问网络，不调用真实模型\n")
            for message, expected in (
                ("附件：活动.txt\n请提取活动时间和地点。", "引用资料 1 份"),
                ("请把上条答复压缩为一句话。", "历史对话 1 轮"),
                ("新建 备忘.md，内容为 周五确认场地。", "已保存"),
                ("wc -m 备忘.md", "7 个字符"),
                ("生成网页：活动.html\n附件：活动.txt\n为读书会制作邀请函。", "已保存"),
            ):
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(message + "\n")
                watcher.tick()
                status = watcher.tick()
                reply = path.read_text(encoding="utf-8").rsplit("**InkRelay · 回复**", 1)[-1]
                if expected not in reply or not status.startswith("已回复"):
                    raise RuntimeError("演示未能完成，请运行测试以定位问题。")
                print("提交  " + message.replace("\n", " · "))
                print("写回  " + reply.split("\n\n")[1] + "\n")
            if ((root / "备忘.md").read_text(encoding="utf-8") != "周五确认场地。" or
                    "<!doctype html>" not in (root / "活动.html").read_text(encoding="utf-8")):
                raise RuntimeError("演示产物未通过核对。")
    print("5 项检查通过。演示使用的临时目录已移除。")
    return 0
