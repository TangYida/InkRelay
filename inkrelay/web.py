"""Opt-in HTTPS sources. No browser, redirects, proxy, cookies or subrequests."""

from html.parser import HTMLParser
from http.client import HTTPSConnection
import ipaddress
import json
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
from urllib.parse import quote, urlsplit

URL = re.compile(r"""https?://[^\s<>"'`，。！？；、（）《》【】“”]+""", re.I)
BYTE_LIMIT = 1024 * 1024
TEXT_LIMIT = 8000
TIMEOUT = 15
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+[a-z][a-z0-9-]{{0,61}}[a-z0-9]")
# Also cover special-purpose ranges treated as global by older Python releases.
_SPECIAL = tuple(map(ipaddress.ip_network, (
    "192.0.0.0/24", "192.88.99.0/24", "2001::/23", "2002::/16", "3fff::/20",
)))
_V6_PUBLIC = ipaddress.ip_network("2000::/3")


def _target(url, hosts):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme != "https" or len(url) > 1800 or "\\" in url
            or len(host) > 253 or not _DOMAIN.fullmatch(host)
            or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa",
                              ".invalid", ".test", ".example", ".onion"))
            or parts.netloc.lower() not in (host, host + ":443")
            or host not in {item.lower() for item in hosts}):
        raise ValueError
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return host, quote(path, safe="/%:@!$&'()*+,;=?-._~")


def _address(host):
    # Resolve once. Fail closed on mixed private and public responses.
    records = socket.getaddrinfo(host + ".", 443, type=socket.SOCK_STREAM)
    for family, _, _, _, address in records:
        ip = ipaddress.ip_address(address[0])
        if (family not in (socket.AF_INET, socket.AF_INET6)
                or not ip.is_global or ip.is_multicast or ip.is_reserved
                or any(ip in network for network in _SPECIAL)
                or (ip.version == 6 and ip not in _V6_PUBLIC)):
            raise ValueError
    if not records:
        raise ValueError
    return records[0][0], records[0][4]


class _PageText(HTMLParser):
    """Extract static text only. No JS execution or CSS layout."""
    skip = {"script", "style", "template", "svg", "noscript", "iframe", "title"}
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.fragments = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.void and (tag in self.skip or "hidden" in dict(attrs)
                                     or (self.hidden and self.hidden[-1] == tag)):
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.fragments.append(" ".join(data.split()))


def _read(response):
    mime = response.headers.get_content_type()
    if (response.status != 200 or mime not in ("text/html", "application/xhtml+xml", "text/plain")
            or response.getheader("Content-Encoding", "identity").lower() != "identity"):
        raise ValueError
    raw = response.read(BYTE_LIMIT + 1)
    length = response.getheader("Content-Length")
    if len(raw) > BYTE_LIMIT or (length is not None and int(length) != len(raw)):
        raise ValueError
    text = raw.decode("utf-8-sig").strip()
    if mime != "text/plain":
        parser = _PageText()
        parser.feed(text)
        parser.close()
        text = "\n".join(parser.fragments)
    if not text or "\x00" in text:
        raise ValueError
    return {"text": text[:TEXT_LIMIT], "truncated": len(text) > TEXT_LIMIT}


def _fetch(host, path):
    family, address = _address(host)
    context = ssl.create_default_context()
    conn = HTTPSConnection(host, timeout=TIMEOUT, context=context)
    # Never allow HTTPConnection to reconnect by hostname after validation.
    conn.auto_open = False
    try:
        with socket.socket(family, socket.SOCK_STREAM) as raw:
            raw.settimeout(TIMEOUT)
            raw.connect(address)
            conn.sock = context.wrap_socket(raw, server_hostname=host)
            conn.request("GET", path, headers={"Connection": "close", "Accept-Encoding": "identity"})
            with conn.getresponse() as response:
                return _read(response)
    finally:
        conn.close()


def _bounded(host, path):
    # Bound DNS, slow-drip responses and parsing together. No input in argv.
    proc = subprocess.run(
        [sys.executable, "-I", str(Path(__file__).resolve())],
        input=json.dumps([host, path]).encode("ascii"), env={},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=True,
    )
    return json.loads(proc.stdout)


def page_sources(message: str, hosts: tuple = ()) -> list:
    """Read at most two explicit URLs after checking every host against the allowlist."""
    urls = list(dict.fromkeys(m.group().rstrip(".,;!?)）]") for m in URL.finditer(message)))
    if not urls:
        return []
    if not hosts:
        raise ValueError("未启用网页读取。请改用共享文件，或请主机端配置 --web-host。")
    if len(urls) > 2:
        raise ValueError("每条消息最多引用两个网页。")
    try:
        targets = [_target(url, hosts) for url in urls]
    except ValueError:
        raise ValueError("仅支持主机已允许的 HTTPS 域名和默认端口，不接受账户信息。") from None
    try:
        return [{"name": url, **_bounded(*target)} for url, target in zip(urls, targets)]
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("无法读取网页。请提供可直接打开的公开 HTTPS 正文，或使用共享文件。") from None


if __name__ == "__main__":
    print(json.dumps(_fetch(*json.load(sys.stdin))))
