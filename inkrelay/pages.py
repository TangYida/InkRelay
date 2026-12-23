"""Render a model's structured text as one offline, script-free HTML article."""

import base64
import hashlib
import html
import json
import re
from urllib.parse import urlsplit

from .files import SOURCE_LIMIT

_STYLE = """
* { box-sizing: border-box }
html { background: #080908; color: #f0f2ee; font-family: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif }
body { margin: 0 auto; padding: clamp(1.3rem, 5vw, 4rem); max-width: 74rem; overflow-wrap: anywhere }
.top, footer, .number { font-family: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif }
.top { display: flex; align-items: baseline; justify-content: space-between;
       padding-top: .85rem; border-top: 1px solid #353b34; color: #a7afa5; font-size: .875rem }
.brand { color: #f0f2ee; font: bold 1.3rem ui-monospace, Menlo, Consolas, monospace; letter-spacing: -.035em }
.brand::before { content: ""; display: inline-block; height: .7em; border-left: .28em solid #baff59; margin-right: .42em }
header { padding: clamp(2.5rem, 6vw, 5rem) 0 2.5rem; border-bottom: 1px solid #353b34 }
h1, h2 { color: #f0f2ee; text-wrap: balance; margin: 0 }
h1 { font-size: clamp(2.2rem, 5vw, 4rem); line-height: 1.25; letter-spacing: -.025em }
h1.long { font-size: clamp(1.8rem, 3.8vw, 3rem) }
p { margin: 0; line-height: 1.95; white-space: pre-line; font-size: 1.125rem; line-break: strict }
header p { max-width: 43em; margin-top: 1.35rem; font-size: clamp(1.1rem, 2vw, 1.35rem); color: #c1c7bf }
section { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2.45fr); gap: 6%;
          padding: 2.2rem 0; border-bottom: 1px solid #2d332c }
h2 { font-size: 1.45rem; line-height: 1.5 }
.number { display: block; font-size: .85rem; color: #baff59; font-weight: 600; letter-spacing: .1em; margin-bottom: .4rem }
footer { padding: 2rem 0; color: #c1c7bf; font-size: .95rem; line-height: 1.9 }
footer h2 { font-size: 1rem }
ol { padding-left: 1.6rem; margin: .6rem 0 }
a { color: #f0f2ee; text-underline-offset: .22em }
a:hover, a:focus-visible { color: #baff59 }
@media (max-width: 45rem) {
  section { display: block; padding: 1.7rem 0 }
  h2 { margin-bottom: .75rem; font-size: 1.3rem }
  .number { display: inline-block; margin: 0 .8rem 0 0; vertical-align: .14em }
  section p { font-size: 1.06rem }
}
@media print {
  html, h1, h2, header p, .number, .brand, .top, footer, a { background: white; color: black }
  body { max-width: none; padding: 0 }
  header, section { display: block; padding: 12pt 0 }
  h1, h1.long { font-size: 22pt }
  h2 { margin: 0 0 6pt; font-size: 14pt }
  h1, h2 { break-after: avoid }
  .number { display: inline; margin-right: 8pt }
  p, header p { font-size: 11pt; line-height: 1.65; orphans: 3; widows: 3 }
  a::after { content: " (" attr(href) ")" }
}
"""
# Permit only this embedded stylesheet, even if another element is introduced.
_STYLE_HASH = base64.b64encode(hashlib.sha256(_STYLE.encode()).digest()).decode("ascii")
_BAD_FORMAT = "网页内容格式有误，请重新生成标题、导语和分节正文。"


def _unique_object(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError(_BAD_FORMAT)
    return item


def _parse(answer):
    if not isinstance(answer, str) or len(answer) > 256 * 1024:
        raise ValueError(_BAD_FORMAT)
    raw = answer.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if len(lines) < 3 or lines[0].strip().lower() not in ("```", "```json") or lines[-1] != "```":
            raise ValueError(_BAD_FORMAT)
        raw = "\n".join(lines[1:-1])
    try:
        spec = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise ValueError(_BAD_FORMAT) from None
    if not isinstance(spec, dict) or spec.keys() != {"title", "intro", "sections"}:
        raise ValueError(_BAD_FORMAT)
    if not isinstance(spec["sections"], list) or not 1 <= len(spec["sections"]) <= 10:
        raise ValueError("请将网页正文分成 1 至 10 节。")
    return spec


def _field(value, label, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value)):
        raise ValueError(f"请提供有效的{label}，长度不超过 {limit} 个字符。")
    return html.escape(value.strip(), quote=True)


def _sources(urls):
    """Accept links only from the caller. Never interpret links in model text."""
    if not isinstance(urls, (list, tuple)) or len(urls) > 10:
        raise ValueError("网页最多附上 10 个来源链接。")
    links = []
    for url in urls:
        try:
            if (not isinstance(url, str) or len(url) > 2048
                    or re.search(r'[\s\x00-\x1f\x7f\ud800-\udfff<>"\\]|%(?![a-fA-F0-9]{2})', url)):
                raise ValueError
            parts = urlsplit(url)
            host = parts.hostname
            if (parts.scheme != "https" or not host or len(host) > 253
                    or parts.username is not None or parts.port == 0 or parts.netloc.endswith(":")
                    or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                               for label in host.split("."))):
                raise ValueError
        except ValueError:
            raise ValueError("请使用不含账号和密码的有效 HTTPS 来源链接。") from None
        links.append(f'<li><a href="{html.escape(url, quote=True)}" rel="noreferrer noopener">{html.escape(host)}</a></li>')
    if not links:
        return ""
    return '<footer><h2>参考资料</h2><ol>' + "".join(links) + "</ol></footer>"


def render_page(answer: str, urls=()) -> str:
    """Build an article from plain text. No fetches or arbitrary HTML allowed."""
    spec = _parse(answer)
    title = _field(spec["title"], "标题", 120)
    intro = _field(spec["intro"], "导语", 1800)
    headline = ' class="long"' if len(spec["title"]) > 30 else ""
    sections = []
    for index, item in enumerate(spec["sections"], 1):
        if not isinstance(item, dict) or item.keys() != {"heading", "text"}:
            raise ValueError(_BAD_FORMAT)
        heading = _field(item["heading"], "小标题", 140)
        text = _field(item["text"], "分节正文", 4000)
        sections.append(
            f'<section><h2><span class="number">{index:02d}</span>{heading}</h2><p>{text}</p></section>'
        )
    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{_STYLE_HASH}'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<style>{_STYLE}</style>
</head>
<body>
<div class="top"><span class="brand">InkRelay</span><span>共 {len(sections)} 节</span></div>
<header><h1{headline}>{title}</h1><p>{intro}</p></header>
<main>{"".join(sections)}</main>
{_sources(urls)}
</body>
</html>
"""
    if len(page.encode("utf-8")) > SOURCE_LIMIT:
        raise ValueError("网页超过 64 KiB，请缩短正文或拆成多篇。")
    return page
