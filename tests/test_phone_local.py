"""휴대폰에서 쓰기 (집 PC + Tailscale)."""
import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))


@pytest.fixture()
def pl(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path / "data"))
    for k in ("CLAUDE_SERVER_TOKEN", "DEEPGRAM_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    import phone_local
    return phone_local


class R:
    def __init__(self, out="", code=0):
        self.stdout, self.returncode = out, code


def test_phone_url_only_tailnet_names(pl):
    assert pl.phone_url("pc-nanam.tail1234.ts.net.") == "https://pc-nanam.tail1234.ts.net"
    for bad in ("", "evil.com", "a.ts.net.evil.com", "pc nanam.ts.net", "javascript:alert(1)"):
        assert pl.phone_url(bad) == ""


def test_ts_status_parses(pl):
    d = {"BackendState": "Running", "Self": {"DNSName": "pc.tail1.ts.net."}}
    st = pl.ts_status("ts", run=lambda *a, **k: R(json.dumps(d)))
    assert st == {"state": "Running", "dns": "pc.tail1.ts.net"}
    assert pl.ts_status("ts", run=lambda *a, **k: R("not json")) == {}

    def boom(*a, **k):
        raise FileNotFoundError
    assert pl.ts_status("ts", run=boom) == {}


def test_find_tailscale_program_files(pl, tmp_path, monkeypatch):
    monkeypatch.setattr(pl.shutil, "which", lambda n: None)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "pf86"))
    assert pl.find_tailscale() == ""
    exe = tmp_path / "pf" / "Tailscale" / "tailscale.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert pl.find_tailscale() == str(exe)


class FakeProc:
    def __init__(self, lines, code=0, hang=False):
        self.stdout = iter(lines)
        self.code, self.hang, self.killed = code, hang, False

    def wait(self, timeout=None):
        if self.hang:
            raise subprocess.TimeoutExpired("ts", timeout)
        return self.code

    def kill(self):
        self.killed = True


def test_serve_uses_tailnet_only_https(pl):
    seen = {}

    def popen(args, **k):
        seen["args"] = args
        return FakeProc(["Available within your tailnet:\n"])
    ok, opened = pl.serve("ts", open_url=lambda u: None, popen=popen)
    assert ok and not opened
    assert seen["args"] == ["ts", "serve", "--bg", "--https=443", "http://127.0.0.1:8787"]
    assert "funnel" not in seen["args"]


def test_serve_opens_consent_page_once(pl):
    urls = []
    lines = ["Serve is not enabled on your tailnet.\n",
             "To enable, visit:\n", "  https://login.tailscale.com/f/serve?node=abc123\n",
             "  https://login.tailscale.com/f/serve?node=abc123\n", "Success.\n"]
    ok, opened = pl.serve("ts", open_url=urls.append, popen=lambda a, **k: FakeProc(lines))
    assert ok and opened
    assert urls == ["https://login.tailscale.com/f/serve?node=abc123"]


def test_serve_ignores_other_links(pl):
    urls = []
    ok, opened = pl.serve("ts", open_url=urls.append,
                          popen=lambda a, **k: FakeProc(["visit https://evil.example.com/x\n"], code=1))
    assert not ok and not opened and urls == []


def test_serve_timeout_kills(pl):
    p = FakeProc([], hang=True)
    ok, _ = pl.serve("ts", open_url=lambda u: None, wait=0.1, popen=lambda a, **k: p)
    assert not ok and p.killed


def test_setup_asks_before_install(pl, monkeypatch):
    monkeypatch.setattr(pl, "has_aiohttp", lambda: False)
    called = []
    monkeypatch.setattr(pl, "install_aiohttp", lambda: called.append(1) or True)
    res = pl.setup()
    assert res["need"] == "install" and not res["ok"] and called == []
    assert "aiohttp" in res["msg"]


def test_setup_install_only_on_press(pl, monkeypatch):
    state = {"has": False}
    monkeypatch.setattr(pl, "has_aiohttp", lambda: state["has"])
    monkeypatch.setattr(pl, "install_aiohttp", lambda: state.update(has=True) or True)
    monkeypatch.setattr(pl, "find_tailscale", lambda: "")
    res = pl.setup(install=True)
    assert state["has"] and res["need"] == "tailscale"


def test_setup_needs_login(pl, monkeypatch):
    monkeypatch.setattr(pl, "has_aiohttp", lambda: True)
    monkeypatch.setattr(pl, "find_tailscale", lambda: "ts")
    monkeypatch.setattr(pl, "ts_status", lambda exe: {"state": "NeedsLogin", "dns": ""})
    assert pl.setup()["need"] == "login"


def test_setup_full_flow(pl, monkeypatch):
    monkeypatch.setattr(pl, "has_aiohttp", lambda: True)
    monkeypatch.setattr(pl, "find_tailscale", lambda: "ts")
    monkeypatch.setattr(pl, "ts_status", lambda exe: {"state": "Running", "dns": "pc.tail9.ts.net"})
    monkeypatch.setattr(pl, "start_hub", lambda: True)
    monkeypatch.setattr(pl, "link_pc", lambda: True)
    monkeypatch.setattr(pl, "serve", lambda exe: (True, False))
    monkeypatch.setattr(pl, "phone_code", lambda: ("123456", 300))
    res = pl.setup()
    assert res["ok"] and res["url"] == "https://pc.tail9.ts.net" and res["code"] == ("123456", 300)
    assert "123456" not in res["msg"]


def test_setup_stops_when_hub_fails(pl, monkeypatch):
    monkeypatch.setattr(pl, "has_aiohttp", lambda: True)
    monkeypatch.setattr(pl, "find_tailscale", lambda: "ts")
    monkeypatch.setattr(pl, "ts_status", lambda exe: {"state": "Running", "dns": "pc.tail9.ts.net"})
    monkeypatch.setattr(pl, "start_hub", lambda: False)
    served = []
    monkeypatch.setattr(pl, "serve", lambda exe: served.append(1) or (True, False))
    assert not pl.setup()["ok"] and served == []


def test_start_hub_skips_when_up(pl):
    called = []
    assert pl.start_hub(popen=lambda *a, **k: called.append(1), is_up=lambda: True)
    assert called == []


def test_child_env_local_only(pl, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x" * 10)
    env = pl._child_env()
    assert env["HOST"] == "127.0.0.1" and env["PORT"] == "8787"
    assert env["CLAUDE_VOICE_DATA"].endswith("server")
    assert env["GEMINI_API_KEY"] == "x" * 10


def test_autostart_off_by_default(pl, monkeypatch):
    called = []
    monkeypatch.setattr(pl, "start_hub", lambda: called.append(1) or True)
    pl.autostart()
    assert called == []


def test_copy_code_has_app_beside_server(pl):
    hub = pl._copy_code()
    assert hub and (hub / "hub.py").exists()
    assert (hub.parent / "app" / "config.py").exists()
    assert not list(hub.parent.rglob("*.pem"))


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.mark.skipif(importlib.util.find_spec("aiohttp") is None, reason="aiohttp 없음")
def test_real_hub_link_and_phone_code(pl, monkeypatch, tmp_path):
    port = _free_port()
    monkeypatch.setattr(pl, "PORT", port)
    monkeypatch.setattr(pl, "LOCAL", f"http://127.0.0.1:{port}")
    procs = []

    def popen(*a, **k):
        p = subprocess.Popen(*a, **k)
        procs.append(p)
        return p
    try:
        assert pl.start_hub(popen=popen, wait=40)
        assert pl.start_hub(popen=popen)            # 두 번째는 그대로
        assert len(procs) == 1
        assert pl.link_pc()
        from config import load_settings
        s = load_settings()
        assert s["server_url"] == pl.LOCAL and s["phone_local"] is True
        got = pl.phone_code()
        assert got and len(got[0]) == 6 and got[0].isdigit()
        import pair_pc
        # 휴대폰처럼 번호로 붙어 보기: 열쇠를 받으면 성공
        import urllib.request
        req = urllib.request.Request(pl.LOCAL + "/api/pair", data=json.dumps({"code": got[0]}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            assert json.loads(r.read())["token"]
        assert pair_pc  # noqa: B018
        log = (Path(os.environ["CLAUDE_VOICE_DATA"]) / "server" / "hub.log").read_bytes()
        import fallback_ai
        assert fallback_ai.api_key("CLAUDE_SERVER_TOKEN").encode() not in log
    finally:
        for p in procs:
            p.kill()
