"""들은 말 기록 (이 PC 안에만): 받아쓴 그대로 / 고친 말 / 고른 명령 / 받아쓴 엔진·시간 / 잘못 들음 표시.

지훈님이 "방금 잘못 들었어"라고 하거나 고쳐 말하면 그 줄에 '잘못 들음'과 맞는 말을 적어 둠.
설정 창 '잘못 들은 말'에서 요약을 보고, '복사'로 클로드 채팅에 붙여 넣어 보낼 수 있음 (자동으로 밖에 보내지 않음).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from config import data_dir

log = logging.getLogger("heard_log")
MAX = 150
_lock = threading.Lock()
_cache: list[dict] | None = None


def _path() -> Path:
    return data_dir() / "heard_log.json"


def _load() -> list[dict]:
    global _cache
    if _cache is None:
        try:
            d = json.loads(_path().read_text(encoding="utf-8"))
            _cache = [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
        except (OSError, ValueError):
            _cache = []
    return _cache


def _save() -> None:
    try:
        p = _path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(_load()[-MAX:], ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        log.warning("들은 말 기록 저장 실패")


def add(raw: str, fixed: str, kind: str, engine: str = "", ms: int = 0, sec: float = 0.0) -> None:
    """한 번 들은 말. engine: deepgram / whisper / vosk."""
    with _lock:
        items = _load()
        items.append({"at": time.time(), "raw": (raw or "")[:300], "fixed": (fixed or "")[:300],
                      "kind": kind or "", "engine": engine or "", "ms": int(ms or 0), "sec": round(float(sec or 0), 1)})
        del items[:-MAX]
        _save()


def mark_last(meant: str = "", why: str = "", within: float = 120.0) -> dict | None:
    """가장 최근 줄에 '잘못 들음' 표시 (맞는 말을 알면 같이). 오래된 줄이면 표시 안 함."""
    with _lock:
        items = _load()
        for d in reversed(items):
            if d.get("miss"):
                continue
            if time.time() - float(d.get("at", 0)) > within:
                return None
            d["miss"] = why or "잘못 들음"
            if meant:
                d["meant"] = meant[:300]
            _save()
            return d
        return None


def set_meant(meant: str, within: float = 600.0) -> dict | None:
    """'잘못 들었다'고 표시한 가장 최근 줄에 맞는 말을 적음 (다시 말해 주셨을 때)."""
    with _lock:
        for d in reversed(_load()):
            if time.time() - float(d.get("at", 0)) > within:
                return None
            if d.get("miss") and not d.get("meant"):
                d["meant"] = (meant or "")[:300]
                _save()
                return d
        return None


def note_fix(heard: str, name: str) -> None:
    """가장 최근 줄에 '이름을 소리로 맞춰 고침' 표시 (예: 윤관홍 -> 윤가놈)."""
    with _lock:
        items = _load()
        if items and time.time() - float(items[-1].get("at", 0)) < 60:
            items[-1]["name_fix"] = f"{heard[:40]} -> {name[:40]}"
            _save()


def items() -> list[dict]:
    with _lock:
        return list(_load())


def clear() -> None:
    with _lock:
        _load().clear()
        _save()


def stats(n: int = 50) -> dict:
    xs = items()[-n:]
    eng: dict[str, int] = {}
    for d in xs:
        e = d.get("engine") or "?"
        eng[e] = eng.get(e, 0) + 1
    return {"n": len(xs), "engines": eng, "miss": sum(1 for d in xs if d.get("miss")),
            "slow": sum(1 for d in xs if d.get("engine") == "deepgram" and d.get("ms", 0) > 2000)}


ENGINE_NAMES = {"deepgram": "Deepgram", "whisper": "PC 받아쓰기", "vosk": "빠른 받아쓰기", "?": "알 수 없음"}


def summary() -> str:
    s = stats()
    if not s["n"]:
        return "아직 들은 말이 없어요."
    eng = ", ".join(f"{ENGINE_NAMES.get(k, k)} {v}번" for k, v in sorted(s["engines"].items(), key=lambda x: -x[1]))
    return f"최근 {s['n']}번 중 {eng}. 잘못 들음 표시 {s['miss']}번."


def report(n: int = 40) -> str:
    """채팅에 붙여 넣을 글 (지훈님이 '복사'를 눌렀을 때만)."""
    lines = ["[클로드 비서 들은 말 기록]", summary()]
    for d in items()[-n:]:
        t = time.strftime("%m-%d %H:%M", time.localtime(float(d.get("at", 0))))
        eng = ENGINE_NAMES.get(d.get("engine") or "?", d.get("engine"))
        line = f"{t} [{eng} {d.get('ms', 0)}ms, {d.get('sec', 0)}초] 들은 말: {d.get('raw', '')}"
        if d.get("fixed") and d.get("fixed") != d.get("raw"):
            line += f" → 고친 말: {d['fixed']}"
        line += f" → {d.get('kind', '')}"
        if d.get("name_fix"):
            line += f" (이름 맞춤: {d['name_fix']})"
        if d.get("miss"):
            line += f"  ✗ {d['miss']}"
            if d.get("meant"):
                line += f" (맞는 말: {d['meant']})"
        lines.append(line)
    return "\n".join(lines)


def reset_cache() -> None:
    global _cache
    with _lock:
        _cache = None
