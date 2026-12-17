"""받아쓰기 자신감이 낮은 이름은 바로 실행하지 않고 짧게 되묻기 (우리 코드, 아이디어만 참고).

- Deepgram 이 돌려주는 낱말별 confidence 를 씀 (요청은 그대로, 응답에 이미 들어 있음).
- 할 일(앱 열기·창 올리기·닫기·유튜브 틀기·카톡)의 '대상 이름' 낱말이 자신감 낮으면 "○○ 맞아요?".
- 이미 아는 이름(가르친 이름·설치된 앱·화면에 보인 이름)과 똑같으면 묻지 않음.
- 기준은 자동: 최근 낱말 자신감 분포에 맞추고, 되물었을 때 '맞아'면 조금 내리고 고쳐 말하면 조금 올림.
- 기록은 이 PC 안 파일(low_conf.json)에 숫자만. 들은 말·이름은 적지 않음.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

from config import data_dir

log = logging.getLogger("low_conf")

# 할 일 종류 -> 대상 이름이 들어 있는 칸
TARGET_KEYS = {
    "open_app": "name", "switch_window": "name", "close_app": "name", "window": "name",
    "close_recent": "name", "youtube": "query", "kakao": "to", "game": "name", "steam": "name",
}
BASE = 0.55
LOW, HIGH = 0.35, 0.65
_lock = threading.Lock()
_state: dict | None = None
_recent: list[float] = []
_STRIP = re.compile(r"[^\w가-힣]+")
_JOSA = re.compile(r"(으로|에서|이랑|하고|랑|를|을|은|는|이|가|에|도|좀|창|앱)$")


def _file():
    return data_dir() / "low_conf.json"


def _load() -> dict:
    global _state
    if _state is None:
        try:
            d = json.loads(_file().read_text(encoding="utf-8"))
            _state = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            _state = {}
    return _state


def _save() -> None:
    try:
        _file().write_text(json.dumps(_load()), encoding="utf-8")
    except OSError:
        pass


def words_of(data: dict) -> list[tuple[str, float]]:
    """Deepgram 응답 -> [(낱말, 자신감)]. 없으면 []."""
    try:
        ws = data["results"]["channels"][0]["alternatives"][0].get("words") or []
    except (KeyError, IndexError, TypeError, AttributeError):
        return []
    out = []
    for w in ws:
        if not isinstance(w, dict):
            continue
        t = str(w.get("punctuated_word") or w.get("word") or "").strip()
        try:
            c = float(w.get("confidence"))
        except (TypeError, ValueError):
            continue
        if t:
            out.append((t, max(0.0, min(1.0, c))))
    return out


def observe(words: list[tuple[str, float]]) -> None:
    """최근 자신감 분포 (기준을 자동으로 맞추는 데만 씀)."""
    with _lock:
        _recent.extend(c for _, c in words)
        del _recent[:-300]


def threshold() -> float:
    """지금 기준. 최근 낱말이 대체로 높으면 그 아래쪽, 피드백으로 조금씩 움직임."""
    with _lock:
        st = _load()
        adj = float(st.get("adj", 0.0))
        rec = sorted(_recent)
    t = BASE
    if len(rec) >= 30:
        med = rec[len(rec) // 2]
        t = med - 0.35
    return max(LOW, min(HIGH, t + adj))


def feedback(was_right: bool) -> None:
    """되물었는데 맞았으면 덜 묻게(기준 내림), 틀렸으면 더 묻게(올림)."""
    with _lock:
        st = _load()
        adj = float(st.get("adj", 0.0)) + (-0.02 if was_right else 0.03)
        st["adj"] = max(-0.2, min(0.15, adj))
        st["right" if was_right else "wrong"] = int(st.get("right" if was_right else "wrong", 0)) + 1
        _save()


def _norm(s: str) -> str:
    return _STRIP.sub("", (s or "").lower())


def _bare(s: str) -> str:
    n = _norm(s)
    while True:
        m = _JOSA.sub("", n)
        if m == n or len(m) < 2:
            return n
        n = m


def target_of(kind: str, params: dict) -> str:
    key = TARGET_KEYS.get(kind)
    if not key:
        return ""
    v = params.get(key)
    return " ".join(str(v).split()) if isinstance(v, str) else ""


def weak_words(target: str, words: list[tuple[str, float]], thr: float) -> list[tuple[str, float]]:
    """대상 이름에 속한 낱말 중 자신감이 기준보다 낮은 것. 대상이 들은 말에 안 보이면 [] (오래된 말 등)."""
    toks = [_bare(t) for t in target.split() if _bare(t)]
    if not toks:
        return []
    hit, weak = 0, []
    for w, c in words:
        b = _bare(w)
        if len(b) < 1:
            continue
        if any(b == t or (len(b) >= 2 and (b in t or t in b)) for t in toks):
            hit += 1
            if c < thr:
                weak.append((w, c))
    return weak if hit else []


def known(target: str, names: list[str]) -> bool:
    b = _bare(target)
    if not b:
        return True
    return any(b == _bare(n) for n in names if n)


def should_ask(kind: str, params: dict, words: list[tuple[str, float]], names: list[str],
               thr: float | None = None) -> str:
    """되물을 대상 이름 (묻지 않으면 '')."""
    if params.get("_named") or params.get("_conf_ok"):
        return ""
    target = target_of(kind, params)
    if not target or not words or len(target) > 30 or known(target, names):
        return ""
    weak = weak_words(target, words, threshold() if thr is None else thr)
    if weak:
        log.info("자신감 낮은 이름 -> 되물음 (낱말 %d개, 최저 %.2f)", len(weak), min(c for _, c in weak))
        return target
    return ""


class Heard:
    """방금 받아쓴 말의 낱말 자신감 (한 번 쓰면 지움, 20초 지나면 버림)."""

    def __init__(self) -> None:
        self.words: list[tuple[str, float]] = []
        self.at = 0.0

    def set(self, words: list[tuple[str, float]]) -> None:
        self.words, self.at = list(words or []), time.time()
        if words:
            observe(words)

    def take(self, max_age: float = 20.0) -> list[tuple[str, float]]:
        w, ok = self.words, time.time() - self.at <= max_age
        self.words, self.at = [], 0.0
        return w if ok else []
