"""클로드 서버: 휴대폰·웹·집 PC 가 모두 여기에 붙습니다.

    python hub.py            (기본 0.0.0.0:8787)

- 접속은 지훈님 전용 토큰으로만 (CLAUDE_VOICE_TOKEN 환경 변수, 없으면 처음 켤 때 data 폴더의 token 파일에 만듦).
- 대화·메모·알림은 서버에 저장되어 집 PC 가 꺼져 있어도 됩니다. PC 조작은 PC 손님이 붙어 있을 때만.
- 바깥에 열 때는 반드시 https(wss) 뒤에 둡니다 (Caddy 같은 앞단이 인증서를 붙임)."""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import uuid
from pathlib import Path

from aiohttp import WSMsgType, web

HERE = Path(__file__).resolve().parent
os.environ.setdefault("CLAUDE_VOICE_DATA", str(HERE / "data"))
os.environ.setdefault("TZ", "Asia/Seoul")
try:
    time.tzset()
except AttributeError:
    pass
sys.path.insert(0, str(HERE))

import server_brain as brain_mod  # noqa: E402
import turn_end  # noqa: E402
import convo_memory  # noqa: E402
import services  # noqa: E402
import weather as weather_mod  # noqa: E402
import webpush  # noqa: E402

log = logging.getLogger("hub")
PC_WAIT = 25.0


def load_token() -> str:
    t = os.environ.get("CLAUDE_VOICE_TOKEN", "").strip()
    if t:
        return t
    from config import data_dir
    f = data_dir() / "token"
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    t = secrets.token_urlsafe(24)
    f.write_text(t, encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
    log.warning("새 접속 토큰을 만들어 %s 에 저장했어요 (값은 기록하지 않음).", f)
    return t


_END = re.compile(r"(?<=[.!?。…])\s+")


def split_sentences(text: str, least: int = 14) -> list[str]:
    """한국어 대답을 문장으로 나눔. 너무 짧은 조각은 앞뒤와 붙임."""
    bits = [b.strip() for b in _END.split(text.strip()) if b and b.strip()]
    out: list[str] = []
    for b in bits:
        if out and (len(out[-1]) < least or len(b) < 6):
            out[-1] = out[-1] + " " + b
        else:
            out.append(b)
    return out or [text]


class Hub:
    def __init__(self, token: str, ai=None, stt=None, tts=None, stream=None, weather_fn=None, live=None):
        self.token = token
        self._pair: dict[str, float] = {}      # 다른 기기 연결 번호 -> 만료 시각 (5분, 한 번만, 최근 셋까지)
        self._used_file_codes: set[str] = set()  # 서버 안에서 만든 번호(pair_codes.json) 중 이미 쓴 것
        self.pc_health: dict = {}               # 집 PC 스스로 점검 결과 (버전·통과 여부·짧은 오류만)
        self._pair_fails: list[float] = []
        self.clients: dict[web.WebSocketResponse, dict] = {}
        self.pc: web.WebSocketResponse | None = None
        self.waiting: dict[str, asyncio.Future] = {}
        self.power_waits: dict[str, asyncio.Future] = {}
        self.lock = asyncio.Lock()
        self.stt = stt or services.transcribe
        self.tts = tts or services.speak
        # 실시간 받아쓰기: 시험에서 가짜를 넣으면 그걸, 아니면 받아쓰기 키가 있을 때만
        self.live = live if live is not None else (None if stt else services.LiveSTT)
        import reminders as rem_mod
        self.reminders = rem_mod.Reminders(self._due_from_thread)
        self.brain = brain_mod.Brain(ai or services.ask_ai, self.reminders, lambda: self.pc is not None,
                                     ask_stream=stream if stream is not None else (None if ai else services.ask_ai_stream),
                                     weather=weather_fn or (None if ai else weather_mod.answer),
                                     web=lambda: (services.ask_web if services.web_ready() else None) if not ai else None)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.http = None
        self._pusher = None
        from config import load_json
        self.brain.names = [str(w) for w in (load_json("pc_names.json", []) or [])][:50]

    # ------------------------------------------------------------ 인증
    def ok_token(self, given: str) -> bool:
        return bool(given) and hmac.compare_digest(given.encode(), self.token.encode())

    # ------------------------------------------------------------ 보내기
    async def send(self, ws, obj: dict) -> None:
        try:
            await ws.send_str(json.dumps(obj, ensure_ascii=False))
        except (ConnectionError, RuntimeError):
            pass

    async def broadcast(self, obj: dict, role: str | None = None) -> None:
        for ws, info in list(self.clients.items()):
            if role is None or info["role"] == role:
                await self.send(ws, obj)

    async def say_to(self, ws, text: str, voice: bool = True, group: str = "") -> None:
        """글은 바로, 목소리는 문장마다 만들어서 첫 문장부터 먼저 보냄 (긴 대답도 빨리 말하기 시작).
        group 이 같으면 웹 앱이 한 말풍선에 이어 붙임 (흘려 받은 대답)."""
        await self._say_finish(ws, await self._say_start(ws, text, voice, group))

    async def _say_start(self, ws, text: str, voice: bool = True, group: str = "") -> list:
        """글을 보내고 목소리 만들기를 바로 시작 (기다리지 않음). 보낼 목소리 목록을 돌려줌."""
        rid = uuid.uuid4().hex[:8]
        msg = {"t": "reply", "id": rid, "text": text}
        if group:
            msg["group"] = group
        await self.send(ws, msg)
        if not (voice and text):
            return []
        return [(f"{rid}.{i}", p, asyncio.create_task(self.tts(p))) for i, p in enumerate(split_sentences(text))]

    async def _say_finish(self, ws, items: list, stop: threading.Event | None = None) -> None:
        """만든 목소리를 순서대로 보냄. 끊겼으면(stop) 남은 건 안 보냄."""
        for vid, part, job in items:
            if stop is not None and stop.is_set():
                job.cancel()
                continue
            try:
                mp3 = await job
                await self.send(ws, {"t": "voice", "id": vid, "mp3": base64.b64encode(mp3).decode()})
            except Exception as e:  # noqa: BLE001
                log.warning("목소리 만들기 실패: %s", type(e).__name__)
                # 기기 안 목소리로라도 읽게 (조용히 글만 뜨지 않게)
                await self.send(ws, {"t": "voice_fail", "id": vid, "text": part})

    async def status(self) -> None:
        await self.broadcast({"t": "status", "pc_online": self.pc is not None,
                              "keys": services.keys_status()})

    # ------------------------------------------------------------ 알림
    def _due_from_thread(self, item: dict) -> None:
        if self.loop:
            asyncio.run_coroutine_threadsafe(self._due(item), self.loop)

    async def _due(self, item: dict) -> None:
        label = item.get("label") or "알림"
        text = "타이머가 끝났어요." if item.get("kind") == "timer" else f"알림이에요. {label}."
        webs = [ws for ws, info in self.clients.items() if info["role"] == "web"]
        if self.pc is not None:     # 집 PC 가 켜져 있으면 PC 에서도 울림 (게임 중 규칙은 PC 가 지킴)
            await self.send(self.pc, {"t": "notify", "text": text, "label": item.get("label") or "알림",
                                      "kind": item.get("kind") or "reminder"})
        if not webs:
            # 휴대폰 화면이 꺼져 연결이 끊겨 있으면 버리지 않고 모아 뒀다가 다시 붙을 때 알려 줌
            self._missed_add(text)
            # 알림 받기를 켠 휴대폰이면 앱이 닫혀 있어도 푸시로 바로 알려 줌
            if self.http and self.pusher.subs():
                await self.pusher.send(self.http, "클로드", text)
            return
        await self.broadcast({"t": "notify", "text": text})
        for ws in webs:
            await self.say_to(ws, text)

    # 놓친 알림 (서버 파일, 하루 지나면 버림)
    def _missed_path(self):
        from config import data_dir
        return data_dir() / "missed.json"

    def _missed_add(self, text: str) -> None:
        items = self._missed_load()
        items.append({"at": time.time(), "text": text})
        self._missed_path().write_text(json.dumps(items[-20:], ensure_ascii=False), encoding="utf-8")

    def _missed_load(self) -> list[dict]:
        try:
            items = json.loads(self._missed_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [d for d in items if time.time() - float(d.get("at", 0)) < 86400]

    async def _missed_flush(self, ws) -> None:
        items = self._missed_load()
        if not items:
            return
        self._missed_path().unlink(missing_ok=True)
        for d in items:
            await self.send(ws, {"t": "notify", "text": d["text"], "at": d["at"]})
        n = len(items)
        await self.say_to(ws, items[0]["text"].replace("알림이에요.", "놓친 알림이 있어요.")
                          if n == 1 else f"연결이 끊긴 동안 알림이 {n}개 있었어요.")

    # ------------------------------------------------------------ 들은 말 처리
    def _spawn(self, ws, text: str, unsure: list[str] | None = None) -> None:
        """대답은 따로 돌림: 대답하는 동안에도 '그만'·다음 말을 바로 받게. 새 말이 오면 하던 대답은 끊음."""
        info = self.clients.get(ws)
        if info is None:
            return
        self._stop_job(info)
        stop = threading.Event()
        info["stop"] = stop
        info["job"] = asyncio.create_task(self.handle_text(ws, text, unsure, stop))

    @staticmethod
    def _stop_job(info: dict) -> bool:
        st, job = info.get("stop"), info.get("job")
        if st is not None and job is not None and not job.done():
            st.set()
            return True
        return False

    async def handle_text(self, ws, text: str, unsure: list[str] | None = None,
                          stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        unsure = [w for w in (unsure or []) if w in text]
        await self.send(ws, {"t": "heard", "text": text, "unsure": unsure})
        loop = asyncio.get_running_loop()
        voice = self.clients.get(ws, {}).get("voice", True)
        parts: asyncio.Queue = asyncio.Queue()
        group = uuid.uuid4().hex[:8]

        async def speak_parts():
            # 문장이 오는 대로 목소리를 바로 만들기 시작하고 (앞 문장 목소리를 기다리지 않음), 보내는 건 순서대로
            order: asyncio.Queue = asyncio.Queue()

            async def deliver():
                while (items := await order.get()) is not None:
                    await self._say_finish(ws, items, stop)
            sender = asyncio.create_task(deliver())
            try:
                while (s := await parts.get()) is not None:
                    if not stop.is_set():
                        order.put_nowait(await self._say_start(ws, s, voice=voice, group=group))
            finally:
                order.put_nowait(None)
                await sender
        speaker = asyncio.create_task(speak_parts())
        on_part = lambda s: loop.call_soon_threadsafe(parts.put_nowait, s)  # noqa: E731
        try:
            async with self.lock:
                res = await loop.run_in_executor(None, lambda: self.brain.handle(text, on_part, unsure=unsure, stop=stop))
        finally:
            parts.put_nowait(None)
            await speaker
        if res.to_pc:
            said = await self.ask_pc(res.to_pc)
            if said is None:
                res.say.append("집 PC가 대답하지 않아요. 잠시 뒤 다시 말씀해 주세요.")
            else:
                res.say.extend(said or ["했어요."])
            convo_memory.add("user", text)               # PC 가 한 일도 서버 대화 기록에
            convo_memory.add("assistant", " ".join(res.say))
        if stop.is_set():
            log.info("대답 중간에 끊음")
            return              # 끊긴 대답은 남은 말도, 끝 신호도 안 보냄 (앱은 이미 다음 말을 듣는 중)
        if res.link:
            await self.send(ws, {"t": "link", "label": res.link["label"], "url": res.link["url"]})
        for line in res.say:
            await self._say_finish(ws, await self._say_start(ws, line, voice), stop)
        if not stop.is_set():
            asked = " ".join(res.streamed + res.say).rstrip().endswith("?")
            await self.send(ws, {"t": "idle", "listen_again": bool(res.pending) or asked, "asked": asked,
                                 "end": res.end, "wait": res.wait})
        if self.pc is not None and not res.to_pc:     # 휴대폰에서 나눈 말을 집 PC 도 알게 (이어서 대화)
            await self.send(self.pc, {"t": "turns", "items": [
                {"who": "user", "text": text[:200]},
                {"who": "me", "text": " ".join(res.streamed + res.say)[:200]}]})

    async def ask_pc(self, text: str) -> list[str] | None:
        if not self.pc:
            return None
        rid = uuid.uuid4().hex[:8]
        fut = asyncio.get_running_loop().create_future()
        self.waiting[rid] = fut
        await self.send(self.pc, {"t": "run", "id": rid, "text": text})
        try:
            return await asyncio.wait_for(fut, PC_WAIT)
        except asyncio.TimeoutError:
            return None
        finally:
            self.waiting.pop(rid, None)

    # ------------------------------------------------------------ 연결
    async def ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)
        try:
            first = await ws.receive(timeout=10)
        except asyncio.TimeoutError:
            await ws.close()
            return ws
        try:
            hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
        except json.JSONDecodeError:
            hello = {}
        if hello.get("t") != "hello" or not self.ok_token(str(hello.get("token", ""))):
            await asyncio.sleep(1.0)   # 토큰 맞추기 막기
            await self.send(ws, {"t": "denied"})
            await ws.close()
            return ws
        role = "pc" if hello.get("role") == "pc" else "web"
        self.clients[ws] = {"role": role, "name": str(hello.get("name", ""))[:40], "voice": True, "mime": ""}
        if role == "pc":
            if self.pc is not None:
                await self.pc.close()
            self.pc = ws
        log.info("%s 연결 (%s)", role, self.clients[ws]["name"])
        await self.send(ws, {"t": "welcome", "pc_online": self.pc is not None, "keys": services.keys_status()})
        await self.status()
        if role == "web":
            await self._missed_flush(ws)
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await self.on_text(ws, msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await self.on_binary(ws, msg.data)
        finally:
            gone = self.clients.pop(ws, None) or {}
            self._stop_job(gone)
            if gone.get("live"):
                await gone["live"].close()
            if self.pc is ws:
                self.pc = None
                await self.status()
            log.info("%s 연결 끊김", role)
        return ws

    async def on_text(self, ws, data: str) -> None:
        try:
            m = json.loads(data)
        except json.JSONDecodeError:
            return
        t = m.get("t")
        info = self.clients.get(ws, {})
        if t == "say" and info.get("role") == "web":
            text = str(m.get("text", "")).strip()[:500]
            if text:
                self._spawn(ws, text)
        elif t == "stop" and info.get("role") == "web":
            if self._stop_job(info):
                await self.send(ws, {"t": "stopped"})
        elif t == "audio":
            info["mime"] = str(m.get("mime", "audio/webm"))[:60]
        elif t == "audio_start" and info.get("role") == "web":
            self._stop_job(info)        # 대답 중에 말을 시작하면 하던 대답은 끊음
            await self._live_start(ws, info, str(m.get("mime", "audio/webm"))[:60])
        elif t == "audio_end" and info.get("role") == "web":
            await self._live_end(ws, info)
        elif t == "audio_cancel":
            live = info.pop("live", None)
            info.pop("chunks", None)
            if live:
                await live.close()
        elif t == "voice":
            info["voice"] = bool(m.get("on", True))
        elif t == "done" and info.get("role") == "pc":
            fut = self.waiting.get(str(m.get("id")))
            if fut and not fut.done():
                fut.set_result([str(s) for s in (m.get("said") or [])][:6])
        elif t == "turn" and info.get("role") == "pc":
            # 집 PC 에서 나눈 말: 휴대폰에서 '아까 PC에서 뭐라 했지'가 되게 서버 기록에
            who = "user" if m.get("who") == "user" else "assistant"
            said = str(m.get("text", "")).strip()[:200]
            if said:
                convo_memory.add(who, said)
        elif t == "ask" and info.get("role") == "pc":
            asyncio.create_task(self._pc_ask(ws, m))
        elif t == "terms" and info.get("role") == "pc":
            words = [str(w)[:40] for w in (m.get("words") or []) if str(w).strip()][:50]
            self.brain.names = words
            from config import save_json
            save_json("pc_names.json", words)   # PC 가 꺼져 있을 때도 이름을 잘 알아듣게 남겨 둠
        elif t == "health" and info.get("role") == "pc":
            self.pc_health = clean_health(m.get("h"))
            from config import save_json
            save_json("pc_health.json", self.pc_health)
        elif t == "power_done" and info.get("role") == "pc":
            fut = self.power_waits.get(str(m.get("id")))
            if fut and not fut.done():
                fut.set_result({"ok": bool(m.get("ok")), "say": str(m.get("say", ""))[:200]})
        elif t == "ping":
            await self.send(ws, {"t": "pong"})

    async def _pc_ask(self, ws, m: dict) -> None:
        """집 PC 에서 들은 말 중 메모·알림처럼 어디서든 같아야 하는 것: 서버 기억으로 처리하고 할 말만 돌려줌
        (PC 가 자기 목소리로 말함). 휴대폰에서 한 메모를 PC 에서도, PC 에서 맞춘 알림이 휴대폰에서도."""
        text = str(m.get("text", "")).strip()[:500]
        say: list[str] = []
        if text:
            loop = asyncio.get_running_loop()
            async with self.lock:
                try:
                    res = await loop.run_in_executor(None, lambda: self.brain.handle(text, None, False))
                    say = list(res.streamed) + list(res.say)
                    if say:     # 들은 말은 PC 가 'turn'으로 보내고, 대답은 여기서 기록
                        convo_memory.add("assistant", " ".join(say))
                except Exception as e:  # noqa: BLE001
                    log.warning("PC 부탁 처리 실패: %s", type(e).__name__)
        await self.send(ws, {"t": "answer", "id": m.get("id"), "say": say[:6], "pending": bool(self.brain.pending)})

    # ------------------------------------------------------------ 실시간 받아쓰기
    async def _live_start(self, ws, info: dict, mime: str) -> None:
        """말 시작: 조각을 모으면서(실패 대비) 실시간 받아쓰기에도 바로 흘려 보냄."""
        old = info.pop("live", None)
        if old:
            await old.close()
        info["mime"], info["chunks"] = mime, []
        if not self.live or not self.http or (self.live is services.LiveSTT and not services.key("DEEPGRAM_API_KEY")):
            return

        async def partial(text):
            await self.send(ws, {"t": "partial", "text": text, "hold": turn_end.hold_ms(text)})
        live = self.live(self.http, mime, self.brain.stt_terms(), partial)
        try:
            await asyncio.wait_for(live.start(), 4)
            info["live"] = live
        except Exception as e:  # noqa: BLE001
            log.warning("실시간 받아쓰기 연결 실패, 끝나고 한 번에: %s", type(e).__name__)

    async def _live_end(self, ws, info: dict) -> None:
        chunks, live = info.pop("chunks", None), info.pop("live", None)
        if chunks is None:
            return
        data = b"".join(chunks)
        text = ""
        if live:
            try:
                text = await live.finish()
            except Exception as e:  # noqa: BLE001
                log.warning("실시간 받아쓰기 마무리 실패: %s", type(e).__name__)
        if text:
            await self._after_stt(ws, text, list(getattr(live, "unsure", []) or []))
        else:
            await self.on_audio(ws, data)     # 실시간이 안 됐으면 모은 걸로 한 번에

    async def on_binary(self, ws, data: bytes) -> None:
        info = self.clients.get(ws, {})
        if "chunks" in info:
            if sum(map(len, info["chunks"])) + len(data) > 8 * 1024 * 1024:
                return
            info["chunks"].append(data)
            live = info.get("live")
            if live:
                try:
                    await live.feed(data)
                except Exception:  # noqa: BLE001
                    info.pop("live", None)
            return
        await self.on_audio(ws, data)

    async def on_audio(self, ws, data: bytes) -> None:
        info = self.clients.get(ws, {})
        if info.get("role") != "web":
            return
        if len(data) < 800:
            await self._after_stt(ws, "")     # 너무 짧으면 그냥 듣기 끝 (화면이 '생각 중'에 멈추지 않게)
            return
        try:
            got: dict = {}
            if self.stt is services.transcribe:      # 확신 낮은 낱말도 받아서 '이렇게 들었는데 맞아요?' 되묻기에 씀
                text = await self.stt(data, info.get("mime") or "audio/webm", self.http, self.brain.stt_terms(), out=got)
            else:
                text = await self.stt(data, info.get("mime") or "audio/webm", self.http, self.brain.stt_terms())
        except Exception as e:  # noqa: BLE001
            log.warning("받아쓰기 실패: %s", e)
            await self.say_to(ws, "받아쓰기가 안 됐어요. 설정에서 받아쓰기 키를 확인해 주세요."
                              if "키" in str(e) else "잘 못 들었어요. 다시 말씀해 주세요.")
            await self.send(ws, {"t": "idle"})
            return
        await self._after_stt(ws, text, got.get("unsure"))

    async def _after_stt(self, ws, text: str, unsure: list[str] | None = None) -> None:
        if not text:
            await self.send(ws, {"t": "heard", "text": ""})
            await self.send(ws, {"t": "idle"})
            return
        self._spawn(ws, text, unsure)

    # ------------------------------------------------------------ 키 설정 (토큰 필요)
    def _authed(self, request: web.Request) -> bool:
        h = request.headers.get("Authorization", "")
        return h.startswith("Bearer ") and self.ok_token(h[7:].strip())

    async def keys_get(self, request):
        if not self._authed(request):
            await asyncio.sleep(1.0)
            raise web.HTTPUnauthorized()
        return web.json_response(services.keys_status())

    async def keys_post(self, request):
        if not self._authed(request):
            await asyncio.sleep(1.0)
            raise web.HTTPUnauthorized()
        body = await request.json()
        try:
            services.save_key(str(body.get("name", "")), str(body.get("value", "")))
        except ValueError:
            raise web.HTTPBadRequest() from None
        await self.status()
        return web.json_response(services.keys_status())

    # ------------------------------------------------------------ 다른 기기 연결 (6자리 번호)
    async def check(self, request):
        """연결 점검: 받아쓰기·대답 AI 키가 맞는지(돈 안 드는 요청), 목소리, 집 PC, 서버 시계. 키 값은 안 돌려줌."""
        await self._need_auth(request)
        items = await services.check_all(self.http, self.tts) if self.http else []
        items.append({"name": "집 PC", "ok": self.pc is not None,
                      "note": "연결돼 있어요" if self.pc is not None else "꺼져 있어요 (대화·메모·알림은 돼요)"})
        ph = self.pc_health
        if ph:
            note = f"{ph.get('version', '?')} " + ("점검 통과" if ph.get("all_ok") else "점검: " + ", ".join(ph.get("errors") or []))
            items.append({"name": "집 PC 점검", "ok": bool(ph.get("all_ok")), "note": note[:160]})
        kst = time.localtime().tm_gmtoff == 9 * 3600
        items.append({"name": "서버 시계", "ok": kst, "note": "한국 시간" if kst else "한국 시간이 아니에요"})
        return web.json_response({"items": items})

    PAIR_SEC = 300

    async def pair_new(self, request):
        """이미 연결된 기기에서 6자리 번호를 받음. 새 기기는 긴 열쇠 대신 이 번호를 넣음."""
        await self._need_auth(request)
        code = f"{secrets.randbelow(10 ** 6):06d}"
        now = time.time()
        self._pair = {c: e for c, e in self._pair.items() if e > now}
        while len(self._pair) >= 3:            # 한꺼번에 살아 있는 번호는 셋까지
            self._pair.pop(min(self._pair, key=self._pair.get))
        self._pair[code] = now + self.PAIR_SEC
        log.info("다른 기기 연결 번호를 만들었어요 (값은 기록하지 않음).")
        return web.json_response({"code": code, "sec": self.PAIR_SEC})

    async def pair_use(self, request):
        now = time.time()
        self._pair_fails = [t for t in self._pair_fails if now - t < 60]
        if len(self._pair_fails) >= 5:          # 번호 맞히기 막기: 1분에 다섯 번까지만 틀릴 수 있음
            await asyncio.sleep(1.0)
            raise web.HTTPTooManyRequests()
        try:
            code = str((await request.json()).get("code", "")).strip()
        except Exception:  # noqa: BLE001
            code = ""
        exp = self._pair.get(code) if re.fullmatch(r"\d{6}", code) else None
        if exp and now < exp:
            self._pair.pop(code, None)          # 한 번 쓰면 끝
            log.info("다른 기기가 연결 번호로 연결됐어요.")
            return web.json_response({"token": self.token})
        if re.fullmatch(r"\d{6}|[a-z0-9]{20,64}", code) and self._use_file_code(code, now):
            # 긴 번호는 Oracle 서버를 처음 만들 때 PC 가 만든 한 번용 번호 (서버엔 해시만 있음)
            log.info("서버에서 만든 연결 번호로 기기가 연결됐어요.")
            return web.json_response({"token": self.token})
        self._pair_fails.append(now)
        await asyncio.sleep(1.0)
        raise web.HTTPUnauthorized()

    def _use_file_code(self, code: str, now: float) -> bool:
        """서버 안에서(fly ssh 로) 만든 번호인지. 파일에는 번호 대신 해시만 있음. 한 번 쓰면 끝."""
        h = code_hash(code)
        if h in self._used_file_codes:
            return False
        codes = read_file_codes()
        if codes.get(h, 0) <= now:
            return False
        self._used_file_codes.add(h)
        codes.pop(h, None)
        try:
            write_file_codes(codes)
        except OSError:
            pass                                # 못 지워도 위에서 '쓴 번호'로 막음
        return True

    # ------------------------------------------------------------ 휴대폰 'PC 전원' 화면 (/power, 토큰 필요)
    POWER_ACTIONS = ("shutdown", "restart", "sleep", "lock", "cancel")
    POWER_CONFIRM = ("shutdown", "restart", "sleep")    # 휴대폰에서 한 번 더 확인해야 하는 것
    POWER_WAIT = 8.0

    async def power_status(self, request):
        await self._need_auth(request)
        ph = self.pc_health or {}
        return web.json_response({"pc_online": self.pc is not None, "version": str(ph.get("version", "")),
                                  "wake": wake_info()})

    async def power_cmd(self, request):
        """끄기·재시작·절전·잠금·취소: 집 PC 비서가 실행. 끄기·재시작·절전은 confirm:true 가 있어야 함."""
        await self._need_auth(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        act = str(body.get("action", ""))
        if act not in self.POWER_ACTIONS:
            raise web.HTTPBadRequest()
        if act in self.POWER_CONFIRM and body.get("confirm") is not True:
            return web.json_response({"ok": False, "why": "confirm", "say": "한 번 더 확인해 주세요."}, status=400)
        if self.pc is None:
            return web.json_response({"ok": False, "why": "pc_off", "say": "집 PC가 꺼져 있거나 연결이 안 돼 있어요."})
        rid = uuid.uuid4().hex[:8]
        fut = asyncio.get_running_loop().create_future()
        self.power_waits[rid] = fut
        log.info("휴대폰에서 전원 명령: %s", act)
        try:
            await self.send(self.pc, {"t": "power", "id": rid, "action": act})
            res = await asyncio.wait_for(fut, self.POWER_WAIT)
        except asyncio.TimeoutError:
            res = {"ok": False, "say": "PC가 대답하지 않았어요. 잠시 뒤에 상태를 다시 봐 주세요."}
        finally:
            self.power_waits.pop(rid, None)
        return web.json_response(res)

    async def power_wake(self, request):
        """켜기: 꺼진 PC 는 비서가 없으니 서버가 직접 못 켬. 집 공유기의 원격 켜기(WOL)를 쓰는 방법을 알려 줌."""
        await self._need_auth(request)
        if self.pc is not None:
            return web.json_response({"ok": True, "already": True, "say": "이미 켜져 있어요."})
        w = wake_info()
        return web.json_response({"ok": False, "why": "need_router", "wake": w, "say": w["how"]})

    async def pc_run(self, request):
        """전원 화면의 '부탁하기' 칸·빠른 버튼: 집 PC 비서에게 글로 시킴 (프로그램 켜기·소리·창 등)."""
        await self._need_auth(request)
        try:
            text = str((await request.json()).get("text", "")).strip()[:300]
        except Exception:  # noqa: BLE001
            text = ""
        if not text:
            raise web.HTTPBadRequest()
        if self.pc is None:
            return web.json_response({"ok": False, "why": "pc_off", "say": ["집 PC가 꺼져 있어요."]})
        said = await self.ask_pc(text)
        if said is None:
            return web.json_response({"ok": False, "say": ["PC가 대답하지 않았어요."]})
        return web.json_response({"ok": True, "say": said or ["했어요."]})

    # ------------------------------------------------------------ 앱이 닫혀 있어도 알림 (웹 푸시, 토큰 필요)
    @property
    def pusher(self) -> webpush.Pusher:
        if self._pusher is None:
            from config import data_dir
            self._pusher = webpush.Pusher(data_dir())
        return self._pusher

    async def _need_auth(self, request):
        if not self._authed(request):
            await asyncio.sleep(1.0)
            raise web.HTTPUnauthorized()

    async def push_key(self, request):
        await self._need_auth(request)
        return web.json_response({"key": self.pusher.vapid.public})

    async def push_sub(self, request):
        await self._need_auth(request)
        body = await request.json()
        proto = request.headers.get("X-Forwarded-Proto", request.scheme)
        origin = f"{proto}://{request.host}"
        if body.get("off"):
            self.pusher.remove(str((body.get("sub") or {}).get("endpoint", "")))
            return web.json_response({"ok": True})
        if not self.pusher.add(body.get("sub") or {}, origin):
            raise web.HTTPBadRequest()
        return web.json_response({"ok": True})


def make_app(hub: Hub) -> web.Application:
    app = web.Application(client_max_size=8 * 1024 * 1024)

    async def on_start(app_):
        import aiohttp
        hub.loop = asyncio.get_running_loop()
        hub.http = aiohttp.ClientSession()
        hub.reminders.start()

    async def on_stop(app_):
        hub.reminders.stop()
        if hub.http:
            await hub.http.close()

    async def index(request):
        return web.FileResponse(HERE / "static" / "index.html",
                                headers={"Cache-Control": "no-cache"})

    async def sw(request):
        return web.FileResponse(HERE / "static" / "sw.js",
                                headers={"Cache-Control": "no-cache", "Content-Type": "text/javascript"})

    async def manifest(request):
        return web.FileResponse(HERE / "static" / "manifest.webmanifest",
                                headers={"Content-Type": "application/manifest+json"})

    async def power_page(request):
        return web.FileResponse(HERE / "static" / "power.html", headers={"Cache-Control": "no-cache"})

    async def power_manifest(request):
        return web.FileResponse(HERE / "static" / "power.webmanifest",
                                headers={"Content-Type": "application/manifest+json"})

    async def health(request):
        return web.json_response({"ok": True, "pc_online": hub.pc is not None})

    app.on_startup.append(on_start)
    app.on_cleanup.append(on_stop)
    app.router.add_get("/", index)
    app.router.add_get("/ws", hub.ws)
    app.router.add_get("/healthz", health)
    app.router.add_get("/sw.js", sw)
    app.router.add_get("/manifest.webmanifest", manifest)
    app.router.add_get("/api/keys", hub.keys_get)
    app.router.add_post("/api/keys", hub.keys_post)
    app.router.add_get("/api/push/key", hub.push_key)
    app.router.add_post("/api/push/sub", hub.push_sub)
    app.router.add_post("/api/pair/new", hub.pair_new)
    app.router.add_post("/api/pair", hub.pair_use)
    app.router.add_post("/api/check", hub.check)
    app.router.add_get("/power", power_page)
    app.router.add_get("/power.webmanifest", power_manifest)
    app.router.add_get("/api/power", hub.power_status)
    app.router.add_post("/api/power", hub.power_cmd)
    app.router.add_post("/api/power/wake", hub.power_wake)
    app.router.add_post("/api/pc/run", hub.pc_run)
    app.router.add_static("/static/", HERE / "static", show_index=False)

    @web.middleware
    async def headers(request, handler):
        resp = await handler(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp
    app.middlewares.append(headers)
    return app


FILE_CODE_SEC = 900

WAKE_HOW = {
    "iptime_app": "집 공유기(ipTIME) 앱 'ipTIME WOL'에서 PC를 눌러 켜 주세요. 켜지면 이 화면에 '켜짐'으로 바뀌어요.",
    "none": "꺼진 PC는 아직 원격으로 켤 수 없어요. 공유기 원격 켜기 설정을 마치면 쓸 수 있어요.",
}


def wake_info() -> dict:
    """원격 켜기 방법. data/wake.json 의 mode (iptime_app·none, 없으면 iptime_app). 공유기 비밀번호는 서버에 두지 않음."""
    from config import data_dir
    try:
        mode = str(json.loads((data_dir() / "wake.json").read_text(encoding="utf-8")).get("mode", "iptime_app"))
    except (OSError, ValueError, AttributeError):
        mode = "iptime_app"     # 지훈 님 집 공유기는 ipTIME
    if mode not in WAKE_HOW:
        mode = "none"
    return {"mode": mode, "how": WAKE_HOW[mode]}


def clean_health(h) -> dict:
    """PC 점검 결과에서 정해 둔 칸만 남김 (버전·통과 여부·짧은 오류). 다른 내용은 받지 않음."""
    if not isinstance(h, dict):
        return {}
    checks = h.get("checks") if isinstance(h.get("checks"), dict) else {}
    return {"version": str(h.get("version", ""))[:40], "at": float(h.get("at") or 0),
            "checks": {k: (None if checks.get(k) is None else bool(checks.get(k)))
                       for k in ("start", "notch", "worker", "mic", "stt") if k in checks},
            "critical_ok": bool(h.get("critical_ok")), "all_ok": bool(h.get("all_ok")),
            "errors": [str(e)[:120] for e in (h.get("errors") or [])][:5]}


def code_hash(code: str) -> str:
    import hashlib
    return hashlib.sha256(("claude-pair:" + code).encode()).hexdigest()


def _codes_path() -> Path:
    from config import data_dir
    return data_dir() / "pair_codes.json"


def read_file_codes() -> dict[str, float]:
    try:
        d = json.loads(_codes_path().read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_file_codes(codes: dict[str, float]) -> None:
    p = _codes_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(codes), encoding="utf-8")
    os.replace(tmp, p)


def new_file_code() -> str:
    """서버 안에서 6자리 연결 번호를 만듦 (긴 접속 열쇠를 화면에 꺼내지 않으려고). 15분, 한 번만.
    fly ssh console -C "python /srv/server/hub.py --new-code" 처럼 서버 안에서만 부름."""
    now = time.time()
    codes = {k: v for k, v in read_file_codes().items() if v > now}
    while len(codes) >= 5:
        codes.pop(min(codes, key=codes.get))
    code = f"{secrets.randbelow(10 ** 6):06d}"
    codes[code_hash(code)] = now + FILE_CODE_SEC
    write_file_codes(codes)
    p = _codes_path()
    try:                                        # 관리자(root)로 만들었으면 서버(claude 계정)가 지울 수 있게
        st = p.parent.stat()
        if hasattr(os, "chown") and os.geteuid() == 0:
            os.chown(p, st.st_uid, st.st_gid)
        os.chmod(p, 0o600)
    except (OSError, AttributeError):
        pass
    return code


def main() -> None:
    if "--new-code" in sys.argv:
        print("CODE:" + new_file_code())
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if time.localtime().tm_gmtoff != 9 * 3600:
        # 알림·"오후 3시" 같은 시간이 어긋나지 않게: 서버 시계는 한국 시간이어야 함
        os.environ["TZ"] = "KST-9"
        time.tzset()
        log.warning("서버 시간대가 한국이 아니라서 한국 시간으로 맞췄어요.")
    hub = Hub(load_token())
    web.run_app(make_app(hub), host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8787")))


if __name__ == "__main__":
    main()
