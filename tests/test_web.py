"""Offline tests for the opt-in web reader. No external requests."""

from email.message import Message
import io
import json
import socket
import subprocess
import unittest
from unittest.mock import Mock, patch

from inkrelay import web


class TestWeb(unittest.TestCase):
    @patch.object(web, "_bounded")
    def test_disabled_and_exact_allowlist(self, fetch):
        self.assertEqual(web.page_sources("没有链接"), [])
        with self.assertRaisesRegex(ValueError, "--web-host"):
            web.page_sources("https://example.org")
        for url in ("http://example.org", "https://a.example.org", "https://example.org.invalid",
                    "https://example.org:4430", "https://example.org:", "https://example.org:080",
                    "https://example.org@foo.org", "https://secret@example.org",
                    "https://example.org\\@foo.org", "https://[::1", "https://bad%.org",
                    "https://127.0.0.1", "https://foo.local", "https://foo.internal"):
            with self.subTest(url=url), self.assertRaises(ValueError) as caught:
                web.page_sources("https://example.org/a " + url,
                                 ("example.org", "*.org", "foo.org", "127.0.0.1",
                                  "foo.local", "foo.internal", "bad%.org"))
            self.assertNotIn("secret", str(caught.exception))
        with self.assertRaises(ValueError):
            web.page_sources(" ".join(f"https://example.org/{i}" for i in range(3)), ("example.org",))
        fetch.assert_not_called()

    @patch.object(web, "_bounded", return_value={"text": "资料", "truncated": False})
    def test_url_parsing(self, fetch):
        url = "https://Example.org:443/资料?a=1&b=2#intro"
        message = f"阅读 {url}，{url}。"
        self.assertEqual(web.page_sources(message, ("EXAMPLE.ORG",)),
                         [{"name": url, "text": "资料", "truncated": False}])
        fetch.assert_called_once_with("example.org", "/%E8%B5%84%E6%96%99?a=1&b=2")
        self.assertNotIn("://", web.URL.sub(" ", message + " http://example.com/"))

    @staticmethod
    def record(ip):
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return (family, socket.SOCK_STREAM, 6, "", (ip, 443))

    @patch.object(web.socket, "getaddrinfo")
    def test_all_addresses_checked(self, dns):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.2", "192.0.0.9",
                   "224.1.1.1", "192.0.2.1", "::1", "fc00::1", "ff02::1", "::ffff:127.0.0.1",
                   "2001:db8::1", "2002:7f00:0001::1", "64:ff9b::7f00:1"):
            dns.return_value = [self.record("93.184.216.34"), self.record(ip)]
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                web._address("example.org")
        dns.return_value = []
        with self.assertRaises(ValueError):
            web._address("example.org")

    @patch.object(web.socket, "getaddrinfo")
    @patch.object(web.socket, "socket")
    @patch.object(web.ssl, "create_default_context")
    def test_pins_address_and_validates_site_name(self, tls, make_socket, dns):
        dns.return_value = [self.record("93.184.216.34")]
        raw = make_socket.return_value.__enter__.return_value
        wrapped = tls.return_value.wrap_socket.return_value
        wrapped.makefile.return_value = io.BytesIO(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n"
            b"<head><title>head</title></head><style>style</style><main>Hello &amp; world</main>"
            b"<script>hidden()</script><svg>svg</svg><template>ignored</template>"
            b"<div hidden><div>ignored</div>ignored</div><input hidden><p>Second</p>"
        )
        self.assertEqual(web._fetch("example.org", "/a"),
                         {"text": "Hello & world\nSecond", "truncated": False})
        dns.assert_called_once_with("example.org.", 443, type=socket.SOCK_STREAM)
        raw.connect.assert_called_once_with(("93.184.216.34", 443))
        tls.return_value.wrap_socket.assert_called_once_with(raw, server_hostname="example.org")
        payload = wrapped.sendall.call_args[0][0]
        self.assertIn(b"Host: example.org\r\n", payload)
        self.assertIn(b"GET /a HTTP/1.1", payload)

    @staticmethod
    def response(body, status=200, mime="text/plain", encoding="identity"):
        headers = Message()
        headers["Content-Type"] = mime
        headers["Content-Encoding"] = encoding
        value = Mock(headers=headers, status=status)
        value.getheader = headers.get
        value.read = io.BytesIO(body).read
        return value

    def test_bounds_and_response_types(self):
        long_text = "文" * web.TEXT_LIMIT
        self.assertEqual(web._read(self.response((long_text + "尾").encode())),
                         {"text": long_text, "truncated": True})
        for response in (self.response(b"redirect", 302), self.response(b"error", 404),
                         self.response(b"not html", mime="application/octet-stream"),
                         self.response(b"gz", encoding="gzip"), self.response(b"\xff"),
                         self.response(b" "), self.response(b"a" * (web.BYTE_LIMIT + 1))):
            with self.assertRaises(ValueError):
                web._read(response)

    @patch.object(web.subprocess, "run")
    def test_timeout_and_error_redaction(self, run):
        run.side_effect = subprocess.TimeoutExpired("sensitive details", 1)
        with self.assertRaises(ValueError) as caught:
            web.page_sources("https://example.org/sensitive", ("example.org",))
        self.assertNotIn("sensitive", str(caught.exception))
        args, opts = run.call_args
        self.assertNotIn("sensitive", str(args))
        self.assertEqual(json.loads(opts["input"]), ["example.org", "/sensitive"])
        self.assertEqual(opts["timeout"], web.TIMEOUT)
        self.assertEqual(opts["env"], {})


if __name__ == "__main__":
    unittest.main()
