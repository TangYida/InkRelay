"""Append-only shared inbox. A private write-ahead journal records each transition."""
import uuid
from dataclasses import asdict

from .files import publish_document
from .storage import MAX_BYTES, Paused, normalized, _new_state
from .tasks import prepare, Result, OUTPUT_LIMIT

HISTORY_TURNS = 16
HISTORY_CHARS = 24000
RESERVE = 40 * 1024


def recent(history):
    size = 0
    selected = []
    for turn in reversed(history[-HISTORY_TURNS:]):
        size += len(turn["user"]) + len(turn["assistant"])
        if size > HISTORY_CHARS:
            break
        selected.append(turn)
    return list(reversed(selected))


def _suffix(text, before):
    # Only tolerate changes in trailing whitespace, not edits to old dialogue.
    prefix = before.rstrip()
    if not text.startswith(prefix):
        raise Paused("旧记录已改变。请恢复上次完整记录后再追加，或归档后清空 prompt.md。")
    return text[len(prefix):].strip()


def _reply(job, answer):
    answer = answer.strip()
    if len(answer) > OUTPUT_LIMIT:
        answer = answer[:OUTPUT_LIMIT] + "\n\n（回复已截断）"
    return f"\n**InkRelay · 回复** `{job}`\n\n{answer}\n\n---\n\n"


class Watcher:
    """One writer per share. Additional text may arrive during inference."""

    def __init__(self, storage, respond, backend="demo", hosts=()):
        self.db = storage
        self.respond = respond
        self.backend = backend
        identity = getattr(respond, "context_key", None)
        self.context_key = identity if isinstance(identity, str) else backend
        self.hosts = hosts
        self.observed = None
        self.state = storage.load()

    def _save(self):
        self.db.save(self.state)

    def _begin(self, raw, text, message):
        if len(raw) > MAX_BYTES - RESERVE:
            raise Paused("剩余空间不足，请先归档并清空 prompt.md，再提交本条请求。")
        # A standalone Chat sees only prompt.md, where Markdown rules can
        # appear on both sides of a turn. Keep the ten hex digits, with the
        # previous closing rule's end in JS string units in the low 20 bits.
        # The normalized prefix fits because the inbox is smaller than 1 MiB.
        key = uuid.uuid4().hex[:10]
        if self.state["seen"]:
            end = len(self.state["seen"].rstrip().encode("utf-16-le")) // 2
            key = key[:5] + f"{end:05x}"
        receipt = f"\n\n> **InkRelay · 已接收** `{key}`\n"
        pending = dict(key=key, message=message, marked=text + receipt, backend=self.backend,
                       context=self.context_key)
        self.state["pending"] = pending
        self._save()
        if not self.db.append(raw, receipt):
            self.state["pending"] = None
            self._save()
            return None
        return pending

    def _prepare(self, job):
        # A process killed during inference cannot know whether a provider
        # accepted its request. Never bill the user again by silently retrying.
        if job.get("started"):
            result = Result("上次处理意外中断，结果未确认。如仍需要，请重新追加请求。")
        else:
            if job["context"] != self.context_key:
                raise Paused("有未完成的请求，请用原后端启动以免资料发往其他服务。")
            job["started"] = True
            self._save()
            history = self.state["history"] if self.state["context"] == self.context_key else []
            try:
                result = prepare(job["message"], self.db.root, self.respond, history, self.hosts)
            except (UnicodeError, RecursionError):
                result = Result("返回内容格式无效，请检查输入或模型设置。")
            except (ValueError, RuntimeError) as error:
                result = Result(str(error))
            except OSError:
                result = Result("无法读取共享文件，请检查路径和权限。")
        job["result"] = asdict(result)
        self._save()

    def _publish(self, job):
        prepared = job["result"]
        document = prepared["document"]
        if document:
            try:
                answer = publish_document(self.db.root, **document)
            except FileExistsError:
                answer = "文稿未保存。已有同名文件且内容不同，请换一个文件名。"
            except ValueError as error:
                answer = str(error)
            except OSError:
                answer = "无法确认文稿写入，请核对目录权限和目标文件。"
        else:
            answer = prepared["answer"]
        job["reply"] = _reply(job["key"], answer)
        self._save()

    def _finish(self, job):
        result = job["result"]
        if self.state["context"] != job["context"]:
            self.state["history"] = []
        if result["remember"]:
            turn = dict(user=job["message"], assistant=result["answer"][:OUTPUT_LIMIT])
            self.state["history"] = recent(self.state["history"] + [turn])
        self.state.update(backend=job["backend"], context=job["context"], seen=job["planned"],
                          queued=job["queued"], pending=None)
        self._save()
        return "已回复 " + job["key"]

    def tick(self):
        raw = self.db.snapshot()
        if self.observed != raw:
            self.observed = raw
            return "等待文件稳定"
        text = normalized(raw)
        if not text.strip():
            if self.state["seen"] or self.state["pending"]:
                self.state = _new_state(self.db.marker)
                self._save()
                return "已清空上下文"
            return "空闲"

        job = self.state["pending"]
        if job and not text.startswith(job["marked"].rstrip()):
            if job.get("started"):
                raise Paused("回执被修改，已暂停写回。请恢复含回执的文件，或归档后清空。")
            # Interrupted before the receipt became visible. No model request yet.
            self.state["pending"] = None
            self._save()
            job = None

        if not job:
            if self.state["queued"] and self.state["context"] != self.context_key:
                raise Paused("有排队中的请求，请用原后端启动。")
            added = _suffix(text, self.state["seen"])
            message = "\n\n".join(filter(None, (self.state["queued"], added)))
            if not message:
                return "空闲"
            job = self._begin(raw, text, message)
            if not job:
                return "文件有变化，稍后重试"

        if "result" not in job:
            self._prepare(job)

        # Check the share again after the slow call and before any publication.
        raw = self.db.snapshot()
        text = normalized(raw)
        queued = _suffix(text, job["marked"])
        if "reply" not in job:
            self._publish(job)
        if "planned" in job and text.startswith(job["planned"].rstrip()):
            return self._finish(job)

        job.update(planned=text + job["reply"], queued=queued)
        self._save()
        if not self.db.append(raw, job["reply"]):
            return "文件有变化，稍后重试"
        return self._finish(job)
