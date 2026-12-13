"""Claude API 말고 대답할 수 있는 다른 길.

- Gemini, GPT(OpenAI), Grok(xAI): 셋 다 같은 'chat completions' 방식으로 부릅니다 (키 필요).
- Claude Pro: 이 PC 에 Claude Code 가 claude.ai 구독(Pro)으로 로그인돼 있으면 그걸 불러서 대답합니다.
  API 요금이 따로 나가지 않고 구독 사용 한도를 같이 씁니다. 몇 초 더 걸려요.
- 순서는 설정 "ai_order" 로 정합니다 (설정 창 '대답 AI' 탭). 준비 안 된 길은 건너뜁니다.
- 키는 설정 창에 직접 붙여 넣거나 .env 파일에 적습니다. %APPDATA%\\ClaudeVoice\\.env 에
        GEMINI_API_KEY=...
        OPENAI_API_KEY=...
        XAI_API_KEY=...
- 추가 패키지 없이 파이썬 기본 기능만 씁니다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("fallback")


@dataclass(frozen=True)
class Provider:
    key: str          # 설정에서 쓰는 이름
    label: str        # 노치에 보이는 이름
    base: str
    env: str
    model: str
    kind: str = "http"   # http: 키로 부르는 AI / cli: 이 PC 의 Claude Code


PROVIDERS = {
    "gemini": Provider("gemini", "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
                       "GEMINI_API_KEY", "gemini-3.8-flash"),
    "gpt": Provider("gpt", "GPT", "https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-6-luna"),
    "grok": Provider("grok", "Grok", "https://api.x.ai/v1", "XAI_API_KEY", "grok-4.7"),
    "claude_pro": Provider("claude_pro", "Claude Pro", "", "", "haiku", kind="cli"),
}
ALIASES = {"openai": "gpt", "chatgpt": "gpt", "xai": "grok", "google": "gemini",
           "claude_code": "claude_pro", "pro": "claude_pro", "claude": "claude_api", "api": "claude_api"}
# claude_api 는 brain.py 가 직접 부르는 Claude API (여기 PROVIDERS 에는 없음)
# 2026-12-13 지훈: "클로드 챗을 쓰면 되는 거잖아. GM 말고" -> Claude Pro 먼저, Gemini 는 예비
DEFAULT_ORDER = ["claude_pro", "gemini", "claude_api", "gpt", "grok"]
ALL_ROUTES = ["claude_api", "gemini", "claude_pro", "gpt", "grok"]


class FallbackError(Exception):
    pass


# ---------------------------------------------------------------- 키 읽기
def _env_files() -> list[Path]:
    out = []
    try:
        from config import data_dir, find_hey_claude
        out.append(data_dir() / ".env")
        hc = find_hey_claude()
        if hc:
            out.append(hc / ".env")
    except Exception:  # noqa: BLE001
        pass
    out.append(Path(__file__).resolve().parent.parent / ".env")
    return out


def api_key(env_name: str) -> str:
    if os.environ.get(env_name):
        return os.environ[env_name].strip()
    for p in _env_files():
        try:
            for line in p.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if line.startswith(env_name) and "=" in line and line.split("=", 1)[0].strip() == env_name:
                    v = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if v:
                        return v
        except OSError:
            continue
    return ""


def save_env_key(env_name: str, value: str) -> None:
    """설정 창에서 넣은 키를 %APPDATA%\\ClaudeVoice\\.env 에 씁니다 (빈 값이면 그 줄을 지움)."""
    from config import data_dir
    path = data_dir() / ".env"
    lines = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        pass
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() != env_name]
    value = value.strip()
    if value:
        lines.append(f"{env_name}={value}")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    os.replace(tmp, path)


def route_names(settings: dict) -> list[str]:
    """설정 순서 (모르는 이름은 버리고, 빠진 길은 뒤에 붙임)."""
    out = []
    for name in list(settings.get("ai_order") or DEFAULT_ORDER):
        name = str(name).lower()
        name = ALIASES.get(name, name)
        if name in ALL_ROUTES and name not in out:
            out.append(name)
    for name in ALL_ROUTES:
        if name not in out:
            out.append(name)
    return out


def get_provider(name: str, settings: dict) -> Provider | None:
    p = PROVIDERS.get(name)
    if not p:
        return None
    if p.kind == "cli":
        model = settings.get("claude_pro_model") or p.model
    else:
        model = (settings.get("ai_models") or {}).get(name) or p.model
    return Provider(p.key, p.label, p.base, p.env, model, p.kind)


def ready(name: str, settings: dict) -> bool:
    """이 길을 지금 쓸 수 있는지 (키나 Claude Code 가 있고, 쉬는 중이 아님)."""
    p = PROVIDERS.get(name)
    if not p or not GATES.usable(name):
        return False
    if p.kind == "cli":
        return bool(settings.get("claude_pro_enabled", True)) and bool(claude_code_path(settings))
    return bool(api_key(p.env))


def configured(name: str, settings: dict) -> bool:
    """쉬는 중이든 아니든, 준비는 돼 있는지."""
    p = PROVIDERS.get(name)
    if not p:
        return False
    if p.kind == "cli":
        return bool(settings.get("claude_pro_enabled", True)) and bool(claude_code_path(settings))
    return bool(api_key(p.env))


def order(settings: dict) -> list[Provider]:
    """Claude API 말고 지금 쓸 수 있는 길들, 설정 순서대로."""
    out = []
    for name in route_names(settings):
        if name != "claude_api" and ready(name, settings):
            out.append(get_provider(name, settings))
    return out


def any_available(settings: dict) -> bool:
    return any(configured(n, settings) for n in PROVIDERS)


def max_tries(settings: dict) -> int:
    try:
        return max(1, int(settings.get("ai_max_tries", 3)))
    except (TypeError, ValueError):
        return 3


# ---------------------------------------------------------------- 부르기
def _post(p: Provider, body: dict, timeout: float, key: str | None = None):
    req = urllib.request.Request(
        p.base.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {key or api_key(p.env)}", "Content-Type": "application/json",
                 "Accept": "text/event-stream" if body.get("stream") else "application/json"},
        method="POST")
    try:
        return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (https 고정 주소)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read(300).decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            pass
        low = detail.lower()
        if e.code in (401, 403) or "api key not valid" in low or "api_key_invalid" in low:
            GATES.fail(p.key, "auth", 1800)
        elif e.code == 429:
            GATES.fail(p.key, "rate_limit", 60)
        elif e.code >= 500:
            GATES.fail(p.key, "server", 30)
        raise FallbackError(f"{p.label} {e.code} {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FallbackError(f"{p.label} 연결 실패: {e}") from None


def stream_chat(p: Provider, system: str, messages: list[dict], max_tokens: int = 700,
                connect_timeout: float = 6.0, settings: dict | None = None, cancel=None):
    """글자 조각을 받는 대로 내놓습니다. messages: [{"role": "user"|"assistant", "content": str}]
    cancel: threading.Event. 켜지면 바로 멈춤 (Claude Pro 는 실행 중인 프로그램도 끔)."""
    if p.kind == "cli":
        yield from cli_stream(p, system, messages, settings or {}, cancel=cancel)
        return
    body = {"model": p.model, "stream": True, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}] + messages}
    resp = _post(p, body, connect_timeout)
    with resp:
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
            if cancel is not None and cancel.is_set():
                break
            for ch in obj.get("choices") or []:
                piece = (ch.get("delta") or {}).get("content")
                if piece:
                    yield piece


def complete(p: Provider, system: str, user: str, max_tokens: int = 800, timeout: float = 20.0,
             settings: dict | None = None, key: str | None = None) -> str:
    if p.kind == "cli":
        return cli_complete(p, system, user, settings or {}, timeout=max(timeout, 60.0))
    body = {"model": p.model, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    with _post(p, body, timeout, key) as resp:
        obj = json.loads(resp.read().decode("utf-8", "ignore"))
    try:
        return obj["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise FallbackError(f"{p.label} 대답 형식이 달라요") from None


def complete_json(settings: dict, system: str, user: str, max_tokens: int = 800) -> tuple[dict | None, str]:
    """JSON 으로 대답받기 (초안 쓰기용). 돌려주는 값: (dict 또는 None, 답한 AI 이름)."""
    sys2 = system + "\n\n반드시 JSON 객체 하나만 출력해. 설명이나 ``` 없이."
    for p in order(settings)[: max_tries(settings)]:
        try:
            text = complete(p, sys2, user, max_tokens, settings=settings)
        except FallbackError as e:
            log.warning("%s", e)
            continue
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0)), p.label
            except json.JSONDecodeError:
                pass
    return None, ""


# ---------------------------------------------------------------- Claude Pro (이 PC 의 Claude Code)
_path_cache: tuple[float, str | None] = (0.0, None)


def claude_code_path(settings: dict | None = None) -> str | None:
    """이 PC 에 깔린 Claude Code 실행 파일. PATH 에 없어도 흔히 깔리는 곳을 찾아봄."""
    global _path_cache
    custom = (settings or {}).get("claude_pro_path") or ""
    if custom and Path(custom).is_file():
        return custom
    now = time.time()
    if now - _path_cache[0] < 60:
        return _path_cache[1]
    found = shutil.which("claude")
    if not found:
        home = Path.home()
        cands = [home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude",
                 home / ".claude" / "local" / "claude.exe", home / ".claude" / "local" / "claude",
                 Path(os.environ.get("APPDATA", str(home))) / "npm" / "claude.cmd",
                 Path(os.environ.get("LOCALAPPDATA", str(home))) / "Programs" / "claude" / "claude.exe"]
        found = next((str(c) for c in cands if c.is_file()), None)
    _path_cache = (now, found)
    return found


def _cli_workdir() -> Path:
    try:
        from config import data_dir
        d = data_dir() / "claude_pro"
    except Exception:  # noqa: BLE001
        d = Path.home() / ".claude_voice" / "claude_pro"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cli_env() -> dict:
    env = dict(os.environ)
    # API 키가 넘어가면 Claude Code 가 구독 대신 (잔액 없는) API 로 대답하려 함
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
        env.pop(k, None)
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def _cli_args(p: Provider, system_file: Path, settings: dict, stream: bool = True,
              web: bool | None = None) -> list[str]:
    """한 번 쓰고 버리는 Claude Code 실행 인자. 말은 stdin 으로 JSON 한 줄 (stream-json) 로 넘김.
    그래서 미리 켜 둔 프로세스(_SPARES)에 바로 넣을 수 있어 켜는 시간이 빠짐."""
    exe = claude_code_path(settings)
    if not exe:
        raise FallbackError("Claude Pro: 이 PC 에서 Claude Code 를 찾지 못했어요")
    if web is None:
        web = bool(settings.get("claude_pro_web_search", True))
    args = [exe, "-p", "--model", p.model, "--effort", settings.get("claude_pro_effort", "low"),
            "--system-prompt-file", str(system_file),
            "--tools", "WebSearch" if web else "",
            "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    if web:
        args += ["--allowedTools", "WebSearch"]
    if stream:
        args += ["--include-partial-messages"]
    return args


def user_line(text: str) -> bytes:
    """stream-json 입력 한 줄."""
    return (json.dumps({"type": "user", "message": {"role": "user", "content": text}},
                       ensure_ascii=False) + "\n").encode("utf-8")


class Spares:
    """같은 인자의 Claude Code 를 하나씩 미리 켜 둠. 한 번 쓰면 끄고 다음 걸 또 켜 둠.
    (켜는 데 걸리는 몇 초를 대답 시간에서 뺌. 대화 기록은 매번 새 프로세스라 섞이지 않음)"""

    MAX_IDLE = 600.0   # 오래 놀던 건 버리고 새로 (로그인 갱신 등)

    def __init__(self):
        self._lock = threading.Lock()
        self._idle: dict[tuple, tuple[float, object]] = {}

    def _spawn(self, args: list[str]):
        return _popen_raw(args)

    def take(self, args: list[str]):
        key = tuple(args)
        with self._lock:
            got = self._idle.pop(key, None)
        proc = None
        if got:
            born, proc = got
            if proc.poll() is not None or time.time() - born > self.MAX_IDLE:
                _kill(proc)
                proc = None
        warm = proc is not None
        if proc is None:
            proc = self._spawn(args)
        self.prepare(args)
        log.debug("Claude Pro %s", "미리 켜 둔 것 사용" if warm else "새로 켬")
        return proc

    def prepare(self, args: list[str]) -> None:
        """다음에 쓸 걸 뒤에서 켜 둠."""
        key = tuple(args)

        def run():
            with self._lock:
                if key in self._idle:
                    return
                if len(self._idle) >= 4:          # 너무 많이 켜 두지 않음
                    _, (_, old) = self._idle.popitem()
                    _kill(old)
            try:
                proc = self._spawn(args)
            except FallbackError:
                return
            with self._lock:
                if key in self._idle:
                    _kill(proc)
                else:
                    self._idle[key] = (time.time(), proc)
        threading.Thread(target=run, daemon=True, name="claude-spare").start()

    def close(self) -> None:
        with self._lock:
            items, self._idle = list(self._idle.values()), {}
        for _, proc in items:
            _kill(proc)


def _kill(proc) -> None:
    try:
        proc.kill()
    except (OSError, AttributeError):
        pass


SPARES = Spares()
try:
    import atexit
    atexit.register(SPARES.close)
except Exception:  # noqa: BLE001
    pass


def prewarm(p: Provider, system: str, settings: dict, stream: bool = True, web: bool | None = None) -> None:
    """이 설정으로 쓸 Claude Code 를 미리 켜 둠 (실패해도 조용히)."""
    if not settings.get("claude_pro_warm", True):
        return
    try:
        SPARES.prepare(_cli_args(p, _write_system(system), settings, stream, web))
    except FallbackError:
        pass


def _cli_prompt(messages: list[dict]) -> str:
    """이전 대화는 글자로 붙여서 한 번에 넘김."""
    if len(messages) <= 1:
        return messages[-1]["content"] if messages else ""
    lines = ["[앞선 대화]"]
    for m in messages[:-1]:
        lines.append(("사용자: " if m["role"] == "user" else "클로드: ") + str(m["content"]))
    lines += ["", "[지금 들은 말]", str(messages[-1]["content"])]
    return "\n".join(lines)


def _cli_fail(p: Provider, text: str) -> FallbackError:
    low = text.lower()
    if "sign" in low or "log in" in low or "login" in low or "authentication" in low:
        GATES.fail(p.key, "login", 600)
    elif "limit" in low or "rate" in low:
        GATES.fail(p.key, "usage_limit", 1800)
    return FallbackError(f"{p.label}: {text[:200]}")


def _popen_raw(args: list[str]):
    kw = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
              cwd=str(_cli_workdir()), env=_cli_env())
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # 검은 창 안 띄움
    try:
        return subprocess.Popen(args, **kw)  # noqa: S603 (고정 인자, 사용자 말은 stdin 으로만)
    except OSError as e:
        raise FallbackError(f"Claude Pro 실행 실패: {e}") from None


def _popen(args: list[str]):
    return _popen_raw(args)


def _start(args: list[str], settings: dict):
    """미리 켜 둔 게 있으면 그걸, 없으면 새로."""
    if settings.get("claude_pro_warm", True):
        return SPARES.take(args)
    return _popen_raw(args)


def _write_system(system: str) -> Path:
    """내용마다 다른 파일 (미리 켜 둔 프로세스가 읽을 파일이 바뀌지 않게)."""
    import hashlib
    h = hashlib.sha1(system.encode("utf-8")).hexdigest()[:12]
    d = _cli_workdir()
    f = d / f"system_{h}.txt"
    if not f.exists():
        f.write_text(system, encoding="utf-8")
        try:   # 오래된 파일 정리 (최근 20개만)
            old = sorted(d.glob("system_*.txt"), key=lambda x: x.stat().st_mtime)[:-20]
            for o in old:
                o.unlink()
        except OSError:
            pass
    return f


from text_utils import AI_TAG_LEAD as TAG_HEAD  # noqa: E402  (맨 앞 @none 등 표시)


def cli_stream(p: Provider, system: str, messages: list[dict], settings: dict,
               first_timeout: float = 40.0, total_timeout: float = 120.0, cancel=None):
    """Claude Code 를 비대화형으로 불러 글자 조각을 받는 대로 내놓습니다."""
    proc = _start(_cli_args(p, _write_system(system), settings, stream=True), settings)
    got_text = threading.Event()
    killed = []

    def watchdog():
        start = time.time()
        while proc.poll() is None:
            el = time.time() - start
            if (cancel is not None and cancel.is_set()) or el > total_timeout or \
                    (not got_text.is_set() and el > first_timeout):
                killed.append(True)
                try:
                    proc.kill()
                except OSError:
                    pass
                return
            time.sleep(0.2)
    threading.Thread(target=watchdog, daemon=True, name="claude-pro-watch").start()
    try:
        proc.stdin.write(user_line(_cli_prompt(messages)))
        proc.stdin.close()
    except OSError:
        pass
    emitted = False
    pending: str | None = None   # 두 번째 글 덩어리 앞의 표시(@none 등) 떼기용
    error_text = ""
    try:
        for raw in proc.stdout:
            try:
                obj = json.loads(raw.decode("utf-8", "ignore"))
            except json.JSONDecodeError:
                continue
            t = obj.get("type")
            if t == "stream_event":
                ev = obj.get("event") or {}
                et = ev.get("type")
                if et == "content_block_start" and (ev.get("content_block") or {}).get("type") == "text" and emitted:
                    pending = ""
                elif et == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                    piece = ev["delta"].get("text") or ""
                    if pending is not None:
                        pending += piece
                        if len(pending) < 16 and pending.strip().lstrip("*_`\"'").startswith(("@", "＠")) and not TAG_HEAD.match(pending):
                            continue
                        piece, pending = " " + TAG_HEAD.sub("", pending, count=1), None
                    if piece:
                        got_text.set()
                        emitted = True
                        yield piece
                elif et == "content_block_stop" and pending:
                    piece, pending = " " + TAG_HEAD.sub("", pending, count=1), None
                    yield piece
            elif t == "assistant" and (obj.get("message") or {}).get("model") == "<synthetic>" and not emitted:
                for b in (obj.get("message") or {}).get("content") or []:
                    if b.get("type") == "text":
                        error_text = b.get("text") or error_text
            elif t == "result":
                if obj.get("is_error"):
                    error_text = str(obj.get("result") or error_text or "오류")
                elif not emitted and obj.get("result"):
                    got_text.set()
                    emitted = True
                    yield str(obj["result"])
    finally:
        got_text.set()
        try:
            proc.kill()
        except OSError:
            pass
    if error_text and not emitted:
        raise _cli_fail(p, error_text)
    if killed and not emitted:
        raise FallbackError("Claude Pro: 대답이 너무 늦어서 멈췄어요")
    if not emitted:
        err = b""
        try:
            err = proc.stderr.read(400)
        except Exception:  # noqa: BLE001
            pass
        raise _cli_fail(p, err.decode("utf-8", "ignore") or "대답이 비어 있어요")


def _wait_proc(proc, seconds: float) -> bool:
    try:
        proc.wait(seconds)
        return True
    except subprocess.TimeoutExpired:
        return False


def cli_complete(p: Provider, system: str, user: str, settings: dict, timeout: float = 60.0,
                 web: bool | None = None) -> str:
    proc = _start(_cli_args(p, _write_system(system), settings, stream=False, web=web), settings)
    try:
        out, err = proc.communicate(user_line(user), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise FallbackError("Claude Pro: 대답이 너무 늦어서 멈췄어요") from None
    obj = None
    text = out.decode("utf-8", "ignore").strip()
    for chunk in [text] + text.splitlines()[::-1]:   # 보통은 JSON 하나, 아니면 마지막 result 줄
        try:
            cand = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(cand, dict) and (cand.get("type") == "result" or "result" in cand):
            obj = cand
            break
    if obj is None:
        raise _cli_fail(p, err.decode("utf-8", "ignore") or "대답 형식이 달라요")
    if obj.get("is_error") or not obj.get("result"):
        raise _cli_fail(p, str(obj.get("result") or err.decode("utf-8", "ignore") or "대답이 비어 있어요"))
    return str(obj["result"])


def test_route(name: str, settings: dict, key: str | None = None) -> tuple[bool, str]:
    """설정 창 '연결 확인' 버튼용. (성공 여부, 한 줄 설명)"""
    p = get_provider(name, settings)
    if not p:
        return False, "모르는 AI 예요"
    if p.kind == "cli" and not claude_code_path(settings):
        return False, "이 PC 에서 Claude Code 를 찾지 못했어요"
    if p.kind == "http" and not (key or api_key(p.env)):
        return False, "키가 비어 있어요"
    try:
        text = complete(p, "짧게 대답해.", "'연결됐어요'라고만 말해.", 30, timeout=20.0,
                        settings=settings, key=key)
    except FallbackError as e:
        return False, str(e)[:160]
    GATES.ok(name)
    return True, (text.strip()[:40] or "대답 받음")


# ---------------------------------------------------------------- 쉬게 하기
class Gates:
    """다른 길이 막히면(로그인 안 됨, 한도, 키 오류) 한동안 건너뛰어서 매번 기다리지 않게 함."""

    def __init__(self):
        self.until: dict[str, float] = {}
        self.reason: dict[str, str] = {}

    def usable(self, name: str) -> bool:
        return time.time() >= self.until.get(name, 0.0)

    def fail(self, name: str, reason: str, seconds: float) -> None:
        self.until[name] = max(self.until.get(name, 0.0), time.time() + seconds)
        self.reason[name] = reason
        log.warning("%s 를 %d초 동안 건너뜀: %s", name, seconds, reason)

    def ok(self, name: str) -> None:
        self.until.pop(name, None)
        self.reason.pop(name, None)


GATES = Gates()


# ---------------------------------------------------------------- Claude 쉬게 하기
class ClaudeGate:
    """Claude 가 잔액 부족·키 오류로 실패하면 한동안 바로 다른 AI 로 가서 매번 기다리지 않게 합니다."""

    def __init__(self):
        self.skip_until = 0.0
        self.reason = ""

    def usable(self) -> bool:
        return time.time() >= self.skip_until

    def fail(self, reason: str, seconds: float) -> None:
        self.reason = reason
        self.skip_until = max(self.skip_until, time.time() + seconds)
        log.warning("Claude 를 %d초 동안 쉬게 함: %s", seconds, reason)

    def ok(self) -> None:
        self.skip_until = 0.0
        self.reason = ""


def classify_claude_error(e: Exception) -> tuple[str, float] | None:
    """다른 AI 로 넘어갈 오류인지. (이유, Claude 를 쉬게 할 초) 또는 None(넘어가지 않음)."""
    try:
        import anthropic
    except ImportError:
        return ("no_sdk", 3600)
    msg = str(e).lower()
    if isinstance(e, anthropic.AuthenticationError):
        return ("auth", 1800)
    if isinstance(e, anthropic.PermissionDeniedError):
        return ("permission", 1800)
    if isinstance(e, anthropic.RateLimitError):
        return ("rate_limit", 60)
    if isinstance(e, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return ("connection", 0)
    if isinstance(e, anthropic.APIStatusError):
        code = e.status_code
        if code == 402 or "credit" in msg or "billing" in msg or "balance" in msg:
            return ("credit", 6 * 3600)   # 충전하기 전까지는 돌아오지 않으니 길게 쉼
        if code >= 500:
            return ("server", 30)
    return None
