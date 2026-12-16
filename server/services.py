"""서버의 귀·입·생각: Deepgram 받아쓰기, edge-tts 목소리(프라이데이), 대답 AI.

키는 서버의 .env 파일(지훈님이 설정 화면에 직접 붙여 넣음)이나 환경 변수에서만 읽고, 로그에 적지 않습니다."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import io
import json
import logging
import os
import sys
import urllib.parse
from pathlib import Path

import aiohttp

APP = Path(__file__).resolve().parent.parent / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

log = logging.getLogger("services")

KEY_NAMES = ("GEMINI_API_KEY", "DEEPGRAM_API_KEY", "ANTHROPIC_API_KEY")
VOICE = ("ko-KR-SunHiNeural", "+12%", "+4Hz")   # 프라이데이 (설정 창과 같은 값)
KEYTERMS = ["클로드", "유튜브", "일시정지", "카톡", "메모", "알림", "타이머"]


def env_file() -> Path:
    from config import data_dir
    return data_dir() / ".env"


def key(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if v:
        return v
    f = env_file()
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            k, _, val = ln.partition("=")
            if k.strip() == name:
                return val.strip().strip('"')
    return ""


def save_key(name: str, value: str) -> None:
    """설정 화면에서 붙여 넣은 키 저장 (서버 안 파일, 본인만 읽기)."""
    if name not in KEY_NAMES:
        raise ValueError("모르는 키 이름")
    value = value.strip().replace("\n", "")
    f = env_file()
    lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    lines = [ln for ln in lines if ln.partition("=")[0].strip() != name]
    if value:
        lines.append(f"{name}={value}")
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass


def keys_status() -> dict:
    return {n: bool(key(n)) for n in KEY_NAMES}


# ------------------------------------------------------------------ 귀
async def transcribe(audio: bytes, mime: str, session: aiohttp.ClientSession, extra: list[str] | None = None,
                     out: dict | None = None) -> str:
    """녹음 한 번에 받아쓰기. out 을 주면 out['unsure'] 에 확신이 낮은 낱말을 넣음 (실시간 받아쓰기와 같게)."""
    k = key("DEEPGRAM_API_KEY")
    if not k:
        raise RuntimeError("받아쓰기 키가 없어요")
    q = [("model", "nova-3"), ("language", "ko"), ("smart_format", "true"), ("punctuate", "true")]
    q += [("keyterm", t) for t in list(dict.fromkeys(KEYTERMS + list(extra or [])))[:50]]
    url = "https://api.deepgram.com/v1/listen?" + urllib.parse.urlencode(q)
    async with session.post(url, data=audio, headers={"Authorization": f"Token {k}",
                                                      "Content-Type": mime or "audio/webm"},
                            timeout=aiohttp.ClientTimeout(total=20)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"받아쓰기 오류 {resp.status}")
        obj = await resp.json()
    try:
        alt = obj["results"]["channels"][0]["alternatives"][0]
    except (KeyError, IndexError, TypeError):
        return ""
    if out is not None:
        out["unsure"] = unsure_words(alt)
    return str(alt.get("transcript") or "").strip()


UNSURE_BELOW = 0.45


def unsure_words(alt: dict) -> list[str]:
    """Deepgram 낱말별 확신도로, 받아쓰기가 흔들린 낱말만 (한 글자짜리 토씨·추임새는 뺌)."""
    out = []
    for w in alt.get("words") or []:
        try:
            c = float(w.get("confidence", 1))
        except (TypeError, ValueError):
            continue
        word = str(w.get("punctuated_word") or w.get("word") or "").strip(" .,?!")
        if c < UNSURE_BELOW and len(word) >= 2:
            out.append(word)
    return out


DG_LIVE_URL = "wss://api.deepgram.com/v1/listen"


class LiveSTT:
    """말하는 동안 바로바로 받아쓰기 (Deepgram 실시간). 말이 끝나면 Finalize 로 남은 걸 바로 받음.
    업로드하고 기다리는 시간이 없어서 대답이 빨라지고, 받아쓰는 중인 글자를 화면에 보여 줄 수 있음."""

    def __init__(self, session: aiohttp.ClientSession, mime: str, extra: list[str] | None = None,
                 on_partial=None, url: str | None = None):
        self.session, self.mime, self.on_partial = session, mime, on_partial
        q = [("model", "nova-3"), ("language", "ko"), ("smart_format", "true"), ("punctuate", "true"),
             ("interim_results", "true")]
        q += [("keyterm", t) for t in list(dict.fromkeys(KEYTERMS + list(extra or [])))[:50]]
        self.url = (url or DG_LIVE_URL) + "?" + urllib.parse.urlencode(q)
        self.finals: list[str] = []
        self.unsure: list[str] = []     # 받아쓰기가 확실하지 않은 낱말 (AI 가 짐작하지 않고 되묻게)
        self.ws = None
        self.done = asyncio.Event()
        self.task = None

    async def start(self) -> None:
        k = key("DEEPGRAM_API_KEY")
        if not k:
            raise RuntimeError("받아쓰기 키가 없어요")
        self.ws = await self.session.ws_connect(self.url, headers={"Authorization": f"Token {k}"},
                                                timeout=aiohttp.ClientWSTimeout(ws_close=3), heartbeat=8)
        self.task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for msg in self.ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    obj = json.loads(msg.data)
                except ValueError:
                    continue
                if obj.get("type") != "Results":
                    continue
                try:
                    text = obj["channel"]["alternatives"][0]["transcript"].strip()
                except (KeyError, IndexError, TypeError):
                    text = ""
                if obj.get("is_final"):
                    if text:
                        self.finals.append(text)
                        self.unsure += unsure_words(obj["channel"]["alternatives"][0])
                elif text and self.on_partial:
                    await self.on_partial(" ".join(self.finals + [text]))
                if obj.get("from_finalize"):
                    self.done.set()
        finally:
            self.done.set()

    async def feed(self, chunk: bytes) -> None:
        if self.ws is not None and not self.ws.closed:
            await self.ws.send_bytes(chunk)

    async def finish(self, wait: float = 3.0) -> str:
        if self.ws is None:
            return ""
        try:
            await self.ws.send_str(json.dumps({"type": "Finalize"}))
            await asyncio.wait_for(self.done.wait(), wait)
        except (asyncio.TimeoutError, ConnectionError, RuntimeError):
            pass
        await self.close()
        return " ".join(self.finals).strip()

    async def close(self) -> None:
        if self.ws is not None and not self.ws.closed:
            try:
                await self.ws.send_str(json.dumps({"type": "CloseStream"}))
            except (ConnectionError, RuntimeError):
                pass
            await self.ws.close()
        if self.task:
            self.task.cancel()


# ------------------------------------------------------------------ 입
_SPOKEN: "OrderedDict[str, bytes]" = OrderedDict()   # 자주 하는 짧은 대답 목소리 (메모리에만, 120개까지)


async def speak(text: str) -> bytes:
    """프라이데이 목소리 mp3. (Microsoft 목소리 서버로 대답 글이 갑니다 — PC 판과 같음)
    "알겠어요." 같은 짧은 말은 한 번 만든 목소리를 다시 씀 (바로 말하기 시작)."""
    import talk_style
    rate = talk_style.rate(VOICE[1])          # '천천히 말해 줘' 로 바꾼 빠르기
    short = len(text) <= 24
    ck = f"{rate}|{text}"
    if short and ck in _SPOKEN:
        _SPOKEN.move_to_end(ck)
        return _SPOKEN[ck]
    import edge_tts
    buf = io.BytesIO()
    com = edge_tts.Communicate(text[:600], VOICE[0], rate=rate, pitch=VOICE[2])
    async for chunk in com.stream():
        if chunk["type"] == "audio":
            buf.write(chunk["data"])
    mp3 = buf.getvalue()
    if short and mp3:
        _SPOKEN[ck] = mp3
        while len(_SPOKEN) > 120:
            _SPOKEN.popitem(last=False)
    return mp3


# ------------------------------------------------------------------ 생각
def ask_ai(system: str, messages: list[dict]) -> str:
    """대답 AI. Claude 키가 있으면 Claude 먼저, 안 되면 Gemini(무료 키). 둘 다 없으면 빈 문자열."""
    last = None
    if key("ANTHROPIC_API_KEY"):
        try:
            return _ask_claude(system, messages)
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("Claude 대답 실패, Gemini 로: %s", type(e).__name__)
    if key("GEMINI_API_KEY"):
        return _ask_gemini(system, messages)
    if last:
        raise last
    return ""


MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
WEB_TOOL = {"type": "web_search_20260318", "name": "web_search", "max_uses": 3,
            "user_location": {"type": "approximate", "country": "KR", "timezone": "Asia/Seoul"}}
WEB_NOTE = ("\n최신 정보(뉴스·주가·환율·경기 결과·영업시간·패치 내용 등)가 필요할 때만 웹 검색을 쓰고, "
            "찾은 내용으로 짧게 말하듯 대답한다. 출처 이름은 한 번만 말한다. 검색 전에 '찾아볼게요' 같은 말은 하지 않는다.")
REFUSED = "그건 제가 도와드리기 어려워요."


def _claude():
    import anthropic
    return anthropic.Anthropic(api_key=key("ANTHROPIC_API_KEY"), timeout=45.0)


def _claude_args(system: str, msgs: list, web: bool) -> dict:
    """정책상 거절되면 서버가 알아서 다른 모델로 다시 해 보게 함 (fallbacks 'default')."""
    a = {"model": MODEL, "max_tokens": 900 if web else 600, "system": system + (WEB_NOTE if web else ""),
         "messages": msgs, "output_config": {"effort": "low"},
         # 앞 대화가 같으면 다시 읽지 않게 (빨라지고 싸짐). 대화 끝에 자동으로 표시
         "cache_control": {"type": "ephemeral"},
         "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    if web:
        a["tools"] = [WEB_TOOL]
    return a


def _claude_stream(system: str, messages: list[dict], web: bool):
    """Claude 를 조각으로 받음. 웹 검색 중 잠깐 멈추면(pause_turn) 이어서 받음.
    글 덩어리가 새로 시작되면 줄을 바꿔서 문장이 붙지 않게."""
    client = _claude()
    msgs = _alternate(messages)
    for _ in range(3):
        started = False
        with client.beta.messages.stream(**_claude_args(system, msgs, web)) as st:
            for ev in st:
                if ev.type == "content_block_start" and getattr(ev.content_block, "type", "") == "text":
                    if started:
                        yield "\n"
                    started = True
                elif ev.type == "content_block_delta" and getattr(ev.delta, "type", "") == "text_delta":
                    yield ev.delta.text
            final = st.get_final_message()
        if final.stop_reason == "pause_turn":
            msgs = msgs + [{"role": "assistant", "content": final.content}]
            yield "\n"
            continue
        if final.stop_reason == "refusal" and not started:
            yield REFUSED
        return


def ask_ai_stream(system: str, messages: list[dict], web: bool | None = None):
    """대답 AI 를 조각으로 받음 (첫 문장을 빨리 말하려고). Claude 먼저(필요하면 웹 검색까지), 안 되면 Gemini.
    키가 없으면 아무것도 안 줌."""
    if key("ANTHROPIC_API_KEY"):
        got = False
        try:
            for piece in _claude_stream(system, messages, web_ready() if web is None else web):
                got = True
                yield piece
            return
        except Exception as e:  # noqa: BLE001
            if got:
                return
            log.warning("Claude 흘려 받기 실패, Gemini 로: %s", type(e).__name__)
    if key("GEMINI_API_KEY"):
        import fallback_ai
        p = fallback_ai.PROVIDERS["gemini"]
        body = {"model": p.model, "stream": True, "max_tokens": 500,
                "messages": [{"role": "system", "content": system}] + messages}
        with fallback_ai._post(p, body, 8.0, key("GEMINI_API_KEY")) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                for ch in obj.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content")
                    if piece:
                        yield piece


def web_ready() -> bool:
    return bool(key("ANTHROPIC_API_KEY"))


def _final_text(resp) -> str:
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()


def ask_web(system: str, messages: list[dict]) -> str:
    """실시간 정보가 필요한 질문: Claude 의 웹 검색 도구로 찾아서 짧게 대답 (Claude 키가 있을 때만)."""
    client = _claude()
    msgs = _alternate(messages)
    for _ in range(3):
        resp = client.beta.messages.create(**_claude_args(system, msgs, True))
        if resp.stop_reason == "pause_turn":
            msgs = msgs + [{"role": "assistant", "content": resp.content}]
            continue
        if resp.stop_reason == "refusal":
            return REFUSED
        return _final_text(resp)
    return ""


def _ask_claude(system: str, messages: list[dict]) -> str:
    resp = _claude().beta.messages.create(**_claude_args(system, _alternate(messages), False))
    if resp.stop_reason == "refusal":
        return REFUSED
    return _final_text(resp)


def _alternate(messages: list[dict]) -> list[dict]:
    """Claude 는 user/assistant 가 번갈아 와야 해서 같은 쪽 말은 합칩니다."""
    out: list[dict] = []
    for m in messages:
        role = "assistant" if m.get("role") == "assistant" else "user"
        text = str(m.get("content", ""))
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + text
        else:
            out.append({"role": role, "content": text})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out or [{"role": "user", "content": "안녕"}]


def _ask_gemini(system: str, messages: list[dict]) -> str:
    import fallback_ai
    p = fallback_ai.PROVIDERS["gemini"]
    body = {"model": p.model, "max_tokens": 500,
            "messages": [{"role": "system", "content": system}] + messages}
    with fallback_ai._post(p, body, 20.0, key("GEMINI_API_KEY")) as resp:
        obj = json.loads(resp.read().decode("utf-8", "ignore"))
    return (obj.get("choices") or [{}])[0].get("message", {}).get("content") or ""


# ------------------------------------------------------------------ 점검
CHECK_URLS = {
    "DEEPGRAM_API_KEY": ("https://api.deepgram.com/v1/projects", lambda k: {"Authorization": f"Token {k}"}),
    "ANTHROPIC_API_KEY": ("https://api.anthropic.com/v1/models?limit=1",
                          lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"}),
    "GEMINI_API_KEY": ("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
                       lambda k: {"x-goog-api-key": k}),
}
CHECK_NAMES = {"DEEPGRAM_API_KEY": "받아쓰기 (Deepgram)", "ANTHROPIC_API_KEY": "대답 AI (Claude)",
               "GEMINI_API_KEY": "대답 AI 예비 (Gemini)"}


async def _check_key(name: str, session: aiohttp.ClientSession) -> dict:
    """키가 맞는지 목록 보기 같은 돈 안 드는 요청으로만 확인. 키 값은 돌려주지도 적지도 않음."""
    item = {"name": CHECK_NAMES[name], "ok": False, "note": ""}
    k = key(name)
    if not k:
        item["note"] = "키가 아직 없어요"
        return item
    url, headers = CHECK_URLS[name]
    try:
        async with session.get(url, headers=headers(k), timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                item.update(ok=True, note="연결돼요")
            elif resp.status in (401, 403):
                item["note"] = "키가 맞지 않아요. 다시 붙여 넣어 주세요"
            elif resp.status == 429:
                item.update(ok=True, note="연결은 되는데 지금 요청이 많아요")
            else:
                item["note"] = f"응답 오류 {resp.status}"
    except Exception as e:  # noqa: BLE001
        item["note"] = f"연결 안 됨 ({type(e).__name__})"
    return item


async def _check_voice(tts) -> dict:
    item = {"name": "목소리 (프라이데이)", "ok": False, "note": ""}
    try:
        mp3 = await asyncio.wait_for(tts("점검이에요."), 10)
        if mp3:
            item.update(ok=True, note="돼요")
        else:
            item["note"] = "소리가 비어 있어요"
    except Exception as e:  # noqa: BLE001
        item["note"] = f"안 돼요 ({type(e).__name__})"
    return item


async def check_all(session: aiohttp.ClientSession, tts=None) -> list[dict]:
    jobs = [_check_key(n, session) for n in ("DEEPGRAM_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")]
    jobs.append(_check_voice(tts or speak))
    return list(await asyncio.gather(*jobs))
