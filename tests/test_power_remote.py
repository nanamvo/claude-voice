"""휴대폰 'PC 전원' 화면: 연결된 기기만, 끄기·재시작·절전은 한 번 더 확인, 실제 실행은 집 PC 비서 (실행만 가짜)."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tests"))

aiohttp = pytest.importorskip("aiohttp")
from test_remote_pc import TOKEN, _client, _hub, _make_bot, hubmod  # noqa: E402,F401

AUTH = {"Authorization": "Bearer " + TOKEN}


def test_power_page_and_icon_are_served(hubmod):
    async def go():
        c = await _client(_hub(hubmod), hubmod)
        try:
            r = await c.get("/power")
            html = await r.text()
            assert r.status == 200 and "PC 전원" in html and "apple-touch-icon" in html
            m = await (await c.get("/power.webmanifest")).json(content_type=None)
            assert m["start_url"] == "/power" and m["display"] == "standalone"
            for f in ("power.js", "power.css", "apple-touch-icon.png"):
                assert (await c.get("/static/" + f)).status == 200, f
        finally:
            await c.close()
    asyncio.run(go())


def test_power_needs_key_and_confirm_and_pc(hubmod):
    async def go():
        c = await _client(_hub(hubmod), hubmod)
        try:
            assert (await c.post("/api/power", json={"action": "shutdown", "confirm": True})).status == 401
            assert (await c.get("/api/power")).status == 401
            assert (await c.post("/api/pc/run", json={"text": "디스코드 켜 줘"})).status == 401
            r = await c.post("/api/power", json={"action": "shutdown"}, headers=AUTH)
            assert r.status == 400 and (await r.json())["why"] == "confirm"
            assert (await c.post("/api/power", json={"action": "format_c"}, headers=AUTH)).status == 400
            d = await (await c.post("/api/power", json={"action": "shutdown", "confirm": True}, headers=AUTH)).json()
            assert d["ok"] is False and d["why"] == "pc_off"
            st = await (await c.get("/api/power", headers=AUTH)).json()
            assert st["pc_online"] is False and st["wake"]["mode"] == "iptime_app"
            w = await (await c.post("/api/power/wake", json={}, headers=AUTH)).json()
            assert w["ok"] is False and "ipTIME" in w["say"]
        finally:
            await c.close()
    asyncio.run(go())


@pytest.mark.parametrize("action,confirm,want", [
    ("shutdown", True, ("power", "shutdown", 30)),
    ("restart", True, ("power", "restart", 30)),
    ("sleep", True, ("power", "sleep", 5)),
    ("lock", False, ("power", "lock")),
    ("cancel", False, ("power", "cancel")),
])
def test_power_runs_on_real_pc_assistant(hubmod, monkeypatch, action, confirm, want):
    import actions
    import server_link
    monkeypatch.setenv("CLAUDE_SERVER_TOKEN", TOKEN)
    bot = _make_bot(monkeypatch)
    spoken = []
    monkeypatch.setattr(bot, "_say", lambda t, *a, **k: spoken.append(t))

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
            st = await (await c.get("/api/power", headers=AUTH)).json()
            assert st["pc_online"] is True
            d = await (await c.post("/api/power", json={"action": action, "confirm": confirm}, headers=AUTH)).json()
            assert d["ok"] is True and d["say"], d
            w = await (await c.post("/api/power/wake", json={}, headers=AUTH)).json()
            assert w["ok"] is True and w.get("already")
        finally:
            link.stop()
            await c.close()
    asyncio.run(go())
    assert want in actions.performed, actions.performed
    if action == "sleep":
        actions.power("cancel")          # 시험에서 만든 절전 예약은 지움
    if action in ("shutdown", "restart"):
        for _ in range(40):
            if spoken:
                break
            import time
            time.sleep(0.05)
        assert spoken and "휴대폰에서" in spoken[0]      # PC 앞 사람도 알 수 있게 소리로


def test_phone_quick_ask_runs_on_pc(hubmod, monkeypatch):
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
            d = await (await c.post("/api/pc/run", json={"text": "PC에서 디스코드 켜 줘"}, headers=AUTH)).json()
            assert d["ok"] is True and d["say"], d
        finally:
            link.stop()
            await c.close()
    asyncio.run(go())
    assert ("launch", r"C:\x\Discord.lnk") in actions.performed, actions.performed


def test_unknown_power_word_is_refused_on_pc():
    import server_link
    ok, say = server_link.do_power(None, "format")
    assert ok is False


def test_wol_script_installs_nothing_and_says_what_is_left():
    s = (ROOT / "installer" / "wol_setup.ps1").read_text(encoding="utf-8-sig")
    assert "WakeOnMagicPacket" in s and "HiberbootEnabled" in s
    low = s.lower()
    for bad in ("invoke-webrequest", "start-bitstransfer", "winget", "choco", "iwr ", "curl"):
        assert bad not in low, bad
    assert "ErP" in s and "WOL" in s


def test_saying_turn_on_pc_on_phone_points_to_power_screen(hubmod):
    from test_remote_pc import _until

    async def go():
        c = await _client(_hub(hubmod), hubmod)
        try:
            ws = await c.ws_connect("/ws")
            await ws.send_str(json.dumps({"t": "hello", "token": TOKEN, "role": "web", "name": "phone"}))
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "컴퓨터 켜 줘"}))
            got = await _until(ws, "idle")
            links = [m for m in got if m["t"] == "link"]
            texts = " ".join(m["text"] for m in got if m["t"] == "reply")
            assert links and links[0]["url"] == "/power", got
            assert "꺼져" in texts
        finally:
            await c.close()
    asyncio.run(go())
