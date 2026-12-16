"""Oracle 무료 서버: 준비 글(cloud-init)·서명 확인 설치기·PC 연결 (진짜 코드, 실제 서버·docker 만 가짜)."""
import asyncio
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import oracle_setup  # noqa: E402

REL = Path("/tmp/updrel")


def _inst():
    spec = importlib.util.spec_from_file_location("oracle_install", ROOT / "server" / "vm" / "oracle_install.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _script():
    saved = []
    text = oracle_setup.make_script(save_code=saved.append)
    return text, saved[0]


def test_script_has_only_hash_and_fits():
    text, code = _script()
    assert re.fullmatch(r"[a-z0-9]{32}", code)
    assert code not in text
    assert oracle_setup.code_hash(code) in text
    assert "\r" not in text and len(text.encode()) < oracle_setup.LIMIT
    assert "__INSTALLER__" not in text and "__CODEHASH__" not in text
    assert "wQsn/2CEx85hoxILgHjqnu8xgf1kE4M3grSRjdMhUhU=" in text
    for bad in ("curl ", "wget ", "| sh", "|sh", "API_KEY", "TOKEN="):
        assert bad not in text, bad
    r = subprocess.run(["bash", "-n"], input=text, text=True, capture_output=True)
    assert r.returncode == 0, r.stderr


def test_embedded_installer_is_same_file_and_compiles():
    text, _ = _script()
    body = text.split("<<'PYEOF'\n", 1)[1].split("\nPYEOF\n", 1)[0]
    assert body == (ROOT / "server" / "vm" / "oracle_install.py").read_text(encoding="utf-8").rstrip("\n")
    compile(body, "oracle_install.py", "exec")


def test_new_script_makes_new_code():
    assert _script()[1] != _script()[1]


def test_hash_matches_server():
    sys.path.insert(0, str(ROOT / "server"))
    try:
        import hub
        assert hub.code_hash("abc") == oracle_setup.code_hash("abc")
    finally:
        sys.path.remove(str(ROOT / "server"))


@pytest.mark.parametrize("ip,ok", [("152.70.1.2", "https://152-70-1-2.sslip.io"), (" 1.2.3.4 ", "https://1-2-3-4.sslip.io"),
                                   ("10.0.0.5", ""), ("192.168.0.1", ""), ("127.0.0.1", ""), ("abc", ""), ("1.2.3", "")])
def test_site_url(ip, ok):
    assert oracle_setup.site_url(ip) == ok


def test_connect_waits_then_pairs_and_clears_code(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    ups = iter([False, False, True])
    seen, cleared, msgs = [], [], []
    ok, msg = oracle_setup.connect("1.2.3.4", progress=msgs.append, get_code=lambda: "x" * 32,
                                   clear_code=lambda: cleared.append(1), up=lambda u: next(ups),
                                   pair=lambda u, c: (seen.append((u, c)) or (True, "서버에 연결했어요.")))
    assert ok and seen == [("https://1-2-3-4.sslip.io", "x" * 32)] and cleared == [1]
    assert len(msgs) == 3 and "x" * 32 not in " ".join(msgs)


def test_connect_without_script_or_bad_ip():
    assert not oracle_setup.connect("1.2.3.4", get_code=lambda: "")[0]
    assert not oracle_setup.connect("10.1.1.1", get_code=lambda: "y" * 32)[0]


def test_connect_gives_up(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    ok, msg = oracle_setup.connect("1.2.3.4", get_code=lambda: "y" * 32, up=lambda u: False, wait=0)
    assert not ok and "80·443" in msg


# ------------------------------------------------------------------ 서버 쪽 설치기
def _live_release():
    """지금 공개된 manifest.json 과 그 zip (되돌림용 옛 버전엔 서버가 없어서 공개판을 씀)."""
    mf = REL / "manifest.json"
    if not mf.exists():
        pytest.skip("서명된 릴리스 파일이 없어요")
    m = json.loads(mf.read_text())
    z = REL / m["zip_url"].rsplit("/", 1)[1]
    if not z.exists():
        pytest.skip("릴리스 zip 이 없어요")
    return m, z.read_bytes()


def test_verify_real_manifest_and_reject_tampered():
    inst = _inst()
    m, blob = _live_release()
    assert inst.verify(m)
    bad = dict(m, sha256="0" * 64)
    assert not inst.verify(bad)
    assert hashlib.sha256(blob).hexdigest() == m["sha256"]


def test_extract_real_zip_only_app_and_server(tmp_path):
    inst = _inst()
    m, blob = _live_release()
    inst.extract(blob, tmp_path / "r")
    top = {p.name for p in (tmp_path / "r").iterdir()}
    assert top == {"app", "server"}
    assert (tmp_path / "r" / "server" / "vm" / "docker-compose.yml").exists()


def test_extract_rejects_escape(tmp_path):
    inst = _inst()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("installer/server/hub.py", "x")
        z.writestr("installer/server/vm/docker-compose.yml", "x")
        z.writestr("app/../../evil.py", "x")
    with pytest.raises(ValueError):
        inst.extract(buf.getvalue(), tmp_path / "r")
    assert not (tmp_path / "evil.py").exists()


def _fake_env(inst, tmp_path, m, blob, monkeypatch, up_ok=True):
    monkeypatch.setattr(inst, "ROOT", tmp_path)
    (tmp_path / "site.txt").write_text("1-2-3-4.sslip.io\n")

    def get(url, limit, timeout=60):
        if url == inst.MANIFEST_URL:
            return json.dumps(m).encode()
        assert url == m["zip_url"]
        return blob
    calls = []
    monkeypatch.setattr(inst, "get", get)
    monkeypatch.setattr(inst, "compose", lambda rel, *a: calls.append((Path(rel).name, a)) or (0 if up_ok else 1))
    monkeypatch.setattr(inst, "healthy", lambda wait=240: up_ok)
    monkeypatch.setattr(inst.subprocess, "call", lambda *a, **k: 0)
    return calls


def test_install_switches_and_skips_same_version(tmp_path, monkeypatch):
    inst = _inst()
    m, blob = _live_release()
    calls = _fake_env(inst, tmp_path, m, blob, monkeypatch)
    assert inst.main(["--force"]) == 0
    assert (tmp_path / "version.txt").read_text().strip() == m["version"]
    assert (tmp_path / "current").resolve() == (tmp_path / "rel" / m["version"]).resolve()
    assert calls == [(m["version"], ("up", "-d", "--build", "--remove-orphans"))]
    assert inst.main([]) == 0 and len(calls) == 1          # 같은 버전이면 아무것도 안 함


def test_install_refuses_bad_signature_or_foreign_zip(tmp_path, monkeypatch):
    inst = _inst()
    m, blob = _live_release()
    calls = _fake_env(inst, tmp_path, dict(m, version="2099.1.1.1"), blob, monkeypatch)
    assert inst.main(["--force"]) == 1 and calls == []        # 서명이 버전을 덮지 않음
    calls = _fake_env(inst, tmp_path, m, blob + b"x", monkeypatch)
    assert inst.main(["--force"]) == 1 and calls == []        # 지문 다름


def test_install_rolls_back_when_new_version_fails(tmp_path, monkeypatch):
    inst = _inst()
    m, blob = _live_release()
    prev = tmp_path / "rel" / "2026.1.1.1"
    (prev / "server").mkdir(parents=True)
    (tmp_path / "current").symlink_to(prev)
    (tmp_path / "version.txt").write_text("2026.1.1.1\n")
    calls = _fake_env(inst, tmp_path, m, blob, monkeypatch, up_ok=False)
    assert inst.main([]) == 1
    assert [c[0] for c in calls] == [m["version"], "2026.1.1.1"]
    assert (tmp_path / "current").resolve() == prev.resolve()
    assert (tmp_path / "version.txt").read_text().strip() == "2026.1.1.1"


# ------------------------------------------------------------------ 서버가 긴 한 번용 번호를 받는지
aiohttp = pytest.importorskip("aiohttp")


def test_hub_accepts_long_setup_code_once(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CLAUDE_VOICE_DATA", d)
    sys.path.insert(0, str(ROOT / "server"))
    try:
        import hub
        importlib = __import__("importlib")
        importlib.reload(hub)
        code = oracle_setup.new_code()
        Path(d, "pair_codes.json").write_text(json.dumps({oracle_setup.code_hash(code): time.time() + 3600}))
        orig = asyncio.sleep

        async def fast(sec, *a, **k):
            return await orig(min(sec, 0.01), *a, **k)
        monkeypatch.setattr(asyncio, "sleep", fast)

        async def go():
            h = hub.Hub("tok-oracle", ai=lambda s, m: "네.")
            c = TestClient(TestServer(hub.make_app(h)))
            await c.start_server()
            try:
                r = await c.post("/api/pair", json={"code": code})
                assert r.status == 200 and (await r.json())["token"] == "tok-oracle"
                assert (await c.post("/api/pair", json={"code": code})).status == 401
                assert (await c.post("/api/pair", json={"code": "a" * 32})).status == 401
            finally:
                await c.close()
        asyncio.run(go())
    finally:
        sys.path.remove(str(ROOT / "server"))


def test_pair_pc_keeps_long_code():
    import pair_pc
    seen = {}

    class R:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.body

    def fake(req, timeout=10):
        seen["code"] = json.loads(req.data)["code"]
        return R(b'{"token":""}')
    import urllib.request
    old = urllib.request.urlopen
    urllib.request.urlopen = fake
    try:
        pair_pc.connect("https://1-2-3-4.sslip.io", "AbCd" * 8)
    finally:
        urllib.request.urlopen = old
    assert seen["code"] == "abcd" * 8
