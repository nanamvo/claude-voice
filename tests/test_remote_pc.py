"""휴대폰 -> 서버 -> 집 PC 명령이 정식 기능으로 도는지, PC 를 6자리 번호로 붙이는지 (서버·PC 모두 진짜 코드, 실제 실행만 가짜)."""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

aiohttp = pytest.importorskip("aiohttp")
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

TOKEN = "remote-test-token"


@pytest.fixture()
def hubmod(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CLAUDE_VOICE_DATA", d)
    for n in ("GEMINI_API_KEY", "DEEPGRAM_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_SERVER_TOKEN"):
        monkeypatch.delenv(n, raising=False)
    sys.path.insert(0, str(ROOT / "server"))
    import importlib
    import hub
    importlib.reload(hub)
    yield hub
    sys.path.remove(str(ROOT / "server"))


def _hub(hubmod):
    async def tts(text):
        return b"ID3fake"

    async def stt(data, mime, session, extra=None):
        return data.decode("utf-8", "ignore")
    return hubmod.Hub(TOKEN, ai=lambda s, m: "네.", stt=stt, tts=tts)


async def _client(h, hubmod):
    c = TestClient(TestServer(hubmod.make_app(h)))
    await c.start_server()
    return c


async def _until(ws, kind, limit=30):
    got = []
    for _ in range(limit):
        m = json.loads((await asyncio.wait_for(ws.receive(), 10)).data)
        got.append(m)
        if m["t"] == kind:
            return got
    raise AssertionError(f"{kind} 안 옴: {got}")


def test_server_made_code_pairs_once(hubmod, monkeypatch):
    """fly ssh 로 서버 안에서 만든 번호: 15분, 한 번만, 파일에는 번호 대신 해시."""
    async def go():
        h = _hub(hubmod)
        c = await _client(h, hubmod)
        try:
            code = hubmod.new_file_code()
            raw = (Path(os.environ["CLAUDE_VOICE_DATA"]) / "pair_codes.json").read_text()
            assert code not in raw
            r = await c.post("/api/pair", json={"code": code})
            assert r.status == 200 and (await r.json())["token"] == TOKEN
            assert (await c.post("/api/pair", json={"code": code})).status == 401
            old = hubmod.new_file_code()
            codes = hubmod.read_file_codes()
            codes[hubmod.code_hash(old)] = time.time() - 1
            hubmod.write_file_codes(codes)
            assert (await c.post("/api/pair", json={"code": old})).status == 401
        finally:
            await c.close()
    orig = asyncio.sleep

    async def fast(sec, *a, **k):
        return await orig(min(sec, 0.01), *a, **k)
    monkeypatch.setattr(asyncio, "sleep", fast)
    asyncio.run(go())


def test_several_phone_codes_live_together(hubmod, monkeypatch):
    async def go():
        h = _hub(hubmod)
        c = await _client(h, hubmod)
        auth = {"Authorization": "Bearer " + TOKEN}
        try:
            a = (await (await c.post("/api/pair/new", headers=auth)).json())["code"]
            b = (await (await c.post("/api/pair/new", headers=auth)).json())["code"]
            assert (await c.post("/api/pair", json={"code": a})).status == 200
            assert (await c.post("/api/pair", json={"code": b})).status in (200, 401) if a == b else \
                (await c.post("/api/pair", json={"code": b})).status == 200
        finally:
            await c.close()
    asyncio.run(go())


def test_pc_pairs_with_six_digits_and_keeps_key_hidden(hubmod, monkeypatch, capsys):
    import config
    import pair_pc
    import fallback_ai as fb

    async def go():
        h = _hub(hubmod)
        c = await _client(h, hubmod)
        url = f"http://127.0.0.1:{c.port}"
        try:
            loop = asyncio.get_running_loop()
            ok, msg = await loop.run_in_executor(None, pair_pc.connect, url, "000000" if hubmod.new_file_code() != "000000" else "111111")
            assert not ok
            code = hubmod.new_file_code()
            ok, msg = await loop.run_in_executor(None, pair_pc.connect, url, code[:3] + " " + code[3:])
            assert ok, msg
            assert TOKEN not in msg
            assert fb.api_key("CLAUDE_SERVER_TOKEN") == TOKEN
            assert config.load_settings()["server_url"] == url
            ok, msg = await loop.run_in_executor(None, pair_pc.connect, "ftp://x", "123456")
            assert not ok and "https" in msg
        finally:
            await c.close()
    asyncio.run(go())
    assert TOKEN not in capsys.readouterr().out


def _make_bot(monkeypatch):
    import actions
    import app_finder as af
    import fallback_ai as fb
    from assistant import Assistant
    from config import load_settings
    af._index = [af.Entry("Yu-Gi-Oh! Master Duel", "steam://rungameid/1449850", "steam"),
                 af.Entry("Discord", r"C:\x\Discord.lnk", "start")]
    af._scanned_at = time.time()
    monkeypatch.setattr(af, "refresh", lambda: af._index)
    monkeypatch.setattr(fb, "complete_json", lambda *a, **k: (None, "Gemini"))
    monkeypatch.setattr(fb, "order", lambda s=None: [])
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.speaker.say = lambda t: None
    actions.performed.clear()
    return a


@pytest.mark.parametrize("said,want", [
    ("PC에서 유희왕 마스터 듀얼 켜 줘", ("launch", "steam://rungameid/1449850")),
    ("PC에서 디스코드 켜 줘", ("launch", r"C:\x\Discord.lnk")),
    ("PC에서 유튜브 켜 줘", "youtube"),
    ("디스코드 켜 줘", ("launch", r"C:\x\Discord.lnk")),
    ("컴퓨터로 유튜브에서 유희왕 틀어 줘", "유희왕"),
])
def test_phone_command_runs_on_real_pc_assistant(hubmod, monkeypatch, said, want):
    """휴대폰에서 말한 PC 일 -> 서버 -> 진짜 PC 비서(server_link.Link)가 실행 -> 대답은 휴대폰으로."""
    import actions
    import server_link
    monkeypatch.setenv("CLAUDE_SERVER_TOKEN", TOKEN)
    bot = _make_bot(monkeypatch)

    async def go():
        h = _hub(hubmod)
        c = await _client(h, hubmod)
        link = server_link.Link(bot, f"http://127.0.0.1:{c.port}")
        try:
            assert link.start()
            for _ in range(200):
                if h.pc is not None:
                    break
                await asyncio.sleep(0.05)
            assert h.pc is not None
            ws = await c.ws_connect("/ws")
            await ws.send_str(json.dumps({"t": "hello", "token": TOKEN, "role": "web", "name": "phone"}))
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": said}))
            got = await _until(ws, "idle")
            texts = [m["text"] for m in got if m["t"] == "reply"]
            assert texts, got
            assert not any("꺼져 있" in t for t in texts), texts
        finally:
            link.stop()
            await c.close()
    asyncio.run(go())
    done = actions.performed
    if isinstance(want, tuple):
        assert want in done, done
    else:
        from urllib.parse import unquote
        assert any(want in unquote(str(x)).lower() for x in done), done


def test_where_words_are_dropped_only_with_a_particle():
    import server_link
    f = server_link.strip_where
    assert f("PC에서 유튜브 켜 줘") == "유튜브 켜 줘"
    assert f("집 컴퓨터에서 디스코드 켜 줘") == "디스코드 켜 줘"
    assert f("PC에서 좀 유튜브 꺼 줘") == "유튜브 꺼 줘"
    assert f("컴퓨터 꺼 줘") == "컴퓨터 꺼 줘"          # PC 끄기는 그대로
    assert f("컴퓨터 소리 줄여 줘") == "컴퓨터 소리 줄여 줘"


def test_self_check_reports_only_version_pass_and_short_errors(tmp_path, monkeypatch):
    import self_check
    monkeypatch.setattr(self_check, "HEALTH", tmp_path / "health.json")
    monkeypatch.setattr(self_check, "HISTORY", tmp_path / "health_log.txt")
    h = self_check.build(True, (False, "마이크를 열 수 없어요: x" * 20), (True, ""), True)
    assert h["critical_ok"] and not h["all_ok"]
    assert set(h) == {"version", "at", "pid", "checks", "critical_ok", "all_ok", "errors"}
    assert all(len(e) <= 120 for e in h["errors"])
    self_check.save(h)
    assert json.loads((tmp_path / "health.json").read_text(encoding="utf-8"))["critical_ok"]
    assert "부분 실패" in (tmp_path / "health_log.txt").read_text(encoding="utf-8")
    bad = self_check.build(False, (None, ""), (None, ""), True)
    assert not bad["critical_ok"] and "노치 창이 안 뜸" in bad["errors"]


def test_launcher_reads_this_runs_health(tmp_path, monkeypatch):
    import launcher_next as L
    monkeypatch.setattr(L, "HEALTH", tmp_path / "health.json")
    monkeypatch.setattr(L, "TRIAL", tmp_path / "trial.json")
    start = time.time()
    L.TRIAL.write_text(json.dumps({"version": "2026.12.16.85", "at": start}))
    assert L.trial_health(start) is None                      # 아직 점검 없음
    L.HEALTH.write_text(json.dumps({"version": "2026.12.16.85", "at": start - 100, "critical_ok": False}))
    assert L.trial_health(start) is None                      # 지난번 결과는 안 봄
    L.HEALTH.write_text(json.dumps({"version": "2026.12.16.85", "at": start + 20, "critical_ok": False}))
    assert L.trial_health(start) is False
    L.HEALTH.write_text(json.dumps({"version": "2026.12.16.85", "at": start + 20, "critical_ok": True}))
    assert L.trial_health(start) is True


def test_server_keeps_only_health_fields(hubmod):
    h = hubmod.clean_health({"version": "v", "at": 1, "checks": {"mic": False, "notch": True, "secret": 1},
                             "critical_ok": True, "all_ok": False, "errors": ["마이크 x"], "said": "대화 내용"})
    assert "said" not in h and "secret" not in h["checks"]
    assert h["checks"] == {"notch": True, "mic": False}
