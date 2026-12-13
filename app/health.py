"""비서 상태 기록 (PC 안에만 저장): %APPDATA%\\ClaudeVoice\\logs\\health.json

2026-12-13 지훈님: "한번 허용한 건 계속 허용해." → 매번 PC 쪽에 '로그 읽어 줘' 를 부탁하지 않아도 되게,
비서가 스스로 속도·연결 상태를 숫자로 정리해 둠. 한 번 읽으면 다 보이게.
- 로그 줄의 '틀'과 숫자만 모음. 지훈님이 한 말·화면·메일 내용은 넣지 않음 (record.args 중 숫자/방식 이름만).
- PC 밖으로 아무것도 보내지 않음.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter, deque

_START = time.time()
_lock = threading.Lock()
_d: dict = {
    "reaction_s": deque(maxlen=30),      # 말 끝 → 첫 소리 (초, 방식)
    "intent_s": deque(maxlen=30),        # 할 일 고르기 (초, 누가)
    "intent_timeouts": 0,
    "claude_late_s": deque(maxlen=10),
    "stt_ms": deque(maxlen=30),
    "shared": {},
    "warn": Counter(),
    "warn_last": deque(maxlen=12),
}
_dirty = [False]


def _num(x):
    return round(float(x), 2) if isinstance(x, (int, float)) else None


class _Handler(logging.Handler):
    def emit(self, r: logging.LogRecord) -> None:  # noqa: C901
        try:
            m, a = str(r.msg), r.args if isinstance(r.args, tuple) else ()
            with _lock:
                if m.startswith("반응 시간") and a:
                    _d["reaction_s"].append([_num(a[0]), str(a[-1])[:12]])
                elif m.startswith("할 일 고르기 %") and len(a) >= 2:
                    _d["intent_s"].append([_num(a[0]), str(a[1])[:16]])
                elif m.startswith("할 일 고르기 시간 초과"):
                    _d["intent_timeouts"] += 1
                elif m.startswith("Claude 고르기 늦게") and a:
                    _d["claude_late_s"].append(_num(a[0]))
                elif m.startswith("Deepgram %") and a:
                    _d["stt_ms"].append(_num(a[0]))
                elif m.startswith("공용 메모·일정 읽음") and len(a) >= 4:
                    _d["shared"] = {"at": time.strftime("%m-%d %H:%M"), "ok": True, "sec": _num(a[0]),
                                    "memo_chars": a[1], "events": a[2], "mail": a[3],
                                    "errors": [str(x)[:100] for x in (a[4] if len(a) > 4 and isinstance(a[4], list) else [])]}
                elif m.startswith("공용 메모·일정 읽기 실패") and a:
                    _d["shared"] = {"at": time.strftime("%m-%d %H:%M"), "ok": False, "why": str(a[0])[:150]}
                if r.levelno >= logging.WARNING:
                    _d["warn"][r.name] += 1
                    _d["warn_last"].append(f"{time.strftime('%H:%M:%S')} {r.name} {m[:70]}")
                _dirty[0] = True
        except Exception:  # noqa: BLE001
            pass


def _med(xs):
    xs = sorted(x for x in xs if isinstance(x, (int, float)))
    return xs[len(xs) // 2] if xs else None


def snapshot() -> dict:
    from config import APP_DIR
    try:
        ver = (APP_DIR.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        ver = "?"
    with _lock:
        by: dict[str, list] = {}
        for s, who in _d["intent_s"]:
            by.setdefault(who, []).append(s)
        return {
            "version": ver,
            "written": time.strftime("%Y-%m-%d %H:%M:%S"),
            "uptime_min": round((time.time() - _START) / 60, 1),
            "reaction_median_s": _med([x[0] for x in _d["reaction_s"]]),
            "reaction_recent": list(_d["reaction_s"])[-8:],
            "intent_median_s_by": {k: _med(v) for k, v in by.items()},
            "intent_count_by": {k: len(v) for k, v in by.items()},
            "intent_timeouts": _d["intent_timeouts"],
            "claude_late_s": list(_d["claude_late_s"]),
            "stt_median_ms": _med(_d["stt_ms"]),
            "shared_context": dict(_d["shared"]),
            "warnings_by_module": dict(_d["warn"]),
            "warnings_recent": list(_d["warn_last"]),
        }


def write() -> None:
    from config import data_dir
    p = data_dir() / "logs" / "health.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot(), ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    _dirty[0] = False


_started = [False]


def start(every: float = 60.0) -> None:
    if _started[0]:
        return
    _started[0] = True
    logging.getLogger().addHandler(_Handler(level=logging.INFO))

    def loop():
        time.sleep(15)
        last = 0.0
        while True:
            try:
                if _dirty[0] or time.time() - last > 600:
                    write()
                    last = time.time()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="health").start()
