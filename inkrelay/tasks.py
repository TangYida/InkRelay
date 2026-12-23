"""Only an explicit user request can select an output file or a local operation."""
import re
from dataclasses import dataclass
from pathlib import Path

from .files import document_request, sources_for, validate_name, workspace_command
from .pages import render_page
from .web import URL, page_sources

PAGE = re.compile(r"^(?:请)?(?:生成网页|制作网页|/page)[ \t]*[：:]?[ \t]*([^\n]*)\n([\s\S]+)$", re.I)
INPUT_LIMIT = 16000
OUTPUT_LIMIT = 8000


@dataclass
class Result:
    answer: str = ""
    document: dict = None
    remember: bool = False


def _page_request(message):
    match = PAGE.fullmatch(message)
    if match:
        filename = match[1].strip().strip('`“”"') or "page.html"
        return validate_name(filename, webpage=True), match[2].strip()
    if re.match(r"^(?:请)?(?:生成网页|制作网页|/page)(?:[：:\s]|$)", message):
        raise ValueError("首行写「生成网页：介绍.html」，下一行写内容要求。")
    return None


def prepare(message: str, root: Path, respond, history, hosts=()):
    if len(message) > INPUT_LIMIT:
        return Result(f"新增内容超过 {INPUT_LIMIT} 字，请分段提交。")
    page = _page_request(message)
    export = None if page else document_request(message)
    if not export and not page:
        local = workspace_command(message, root)
        if local is not None:
            return Result(local)
    if export and export[2] is not None:
        return Result(document={"name": export[0], "body": export[2]})
    task = page[1] if page else export[1] if export else message
    files = sources_for(URL.sub(" ", task), root)
    problems = [f["name"] + " · " + f.get("error", "超出读取上限")
                for f in files if f.get("error") or f.get("truncated")]
    if problems:
        return Result("未调用模型，请核对附件。\n\n" + "\n\n".join(problems))
    web = page_sources(task, hosts) if page else []
    if any(f.get("truncated") for f in web):
        return Result("网页原文超过读取上限，请将节选放进文本附件再试。")
    if export:
        task += "\n请只返回要保存的文稿正文。"
    answer = respond(task, history=history, files=files + web, page=bool(page))
    answer = answer.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not answer:
        raise RuntimeError("模型没有返回可用文本。")
    if page:
        body = render_page(answer, [item["name"] for item in web])
        return Result(answer, {"name": page[0], "body": body}, True)
    if export:
        return Result(answer, {"name": export[0], "body": answer}, True)
    return Result(answer, remember=True)
