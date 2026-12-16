"""PC 설정창 '휴대폰 연결' 번호 받기."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import server_link  # noqa: E402


def test_http_url_only_https_or_localhost():
    assert server_link.http_url("wss://a.fly.dev/ws") == "https://a.fly.dev"
    assert server_link.http_url("https://a.fly.dev/") == "https://a.fly.dev"
    assert server_link.http_url("http://127.0.0.1:8799") == "http://127.0.0.1:8799"
    assert server_link.http_url("http://evil.example.com") == ""
    assert server_link.http_url("") == ""


def _serve(reply, seen):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization")))
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_pair_code_gets_six_digits():
    seen = []
    srv = _serve({"code": "123456", "sec": 300}, seen)
    try:
        got = server_link.pair_code(f"http://127.0.0.1:{srv.server_port}", "tok")
    finally:
        srv.shutdown()
    assert got == ("123456", 300)
    assert seen == [("/api/pair/new", "Bearer tok")]


def test_pair_code_rejects_bad_reply_and_missing_key():
    srv = _serve({"code": "abc"}, [])
    try:
        assert server_link.pair_code(f"http://127.0.0.1:{srv.server_port}", "tok") is None
    finally:
        srv.shutdown()
    assert server_link.pair_code("https://x", "") is None
    assert server_link.pair_code("http://not-local.example", "tok") is None
