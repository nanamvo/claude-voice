"""방금 나눈 대화 (이 PC 안에만, 짧게).

대화가 끝나거나(25초 조용) 프로그램을 다시 켜도 10분 안에 나눈 말은 이어서 알아듣게 합니다.
'아까 말한 거', '그거 다시 틀어줘' 같은 말이 무엇을 가리키는지 알게 하려는 용도입니다.
파일: %APPDATA%\\ClaudeVoice\\convo.json  — 마지막 30마디만, 하루 지난 것은 저절로 지웁니다.
설정에서 '실행 기록 기억'(remember_history)을 끄면 적지 않습니다. '기록 지워'로 같이 지워집니다.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

log = logging.getLogger("convo")

KEEP = 30
RECENT_SEC = 600
_DROP_SEC = 86400

_lock = threading.Lock()
_save_lock = threading.Lock()   # 저장은 한 번에 하나씩, 늦게 끝난 옛 저장이 새 것을 덮지 않게
_seq = 0
_written = 0
_items: list[dict] | None = None
_path_override = None   # 시험용


def _path():
    if _path_override is not None:
        return _path_override
    from config import data_dir
    return data_dir() / "convo.json"


def _load() -> list[dict]:
    global _items
    if _items is None:
        try:
            raw = json.loads(_path().read_text(encoding="utf-8"))
            now = time.time()
            _items = [d for d in raw if isinstance(d, dict) and now - float(d.get("at", 0)) < _DROP_SEC][-KEEP:]
        except (OSError, ValueError, TypeError):
            _items = []
    return _items


def _save(items: list[dict], seq: int = 0) -> None:
    global _written
    with _save_lock:
        if seq and seq < _written:
            return
        _write(items)
        _written = max(_written, seq)


def _write(items: list[dict]) -> None:
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except OSError as ex:
        log.info("대화 기억 저장 실패: %s", ex)


def add(who: str, text: str, settings: dict | None = None) -> None:
    """who: 'user' 또는 'me'."""
    text = (text or "").strip()
    if not text or (settings is not None and not settings.get("remember_history", True)):
        return
    with _lock:
        items = _load()
        items.append({"at": time.time(), "who": "me" if who != "user" else "user", "text": text[:200]})
        del items[:-KEEP]
        snap = list(items)
        global _seq
        _seq += 1
        seq = _seq
    threading.Thread(target=_save, args=(snap, seq), daemon=True).start()


def recent(sec: float = RECENT_SEC, limit: int = 12) -> list[tuple[str, str]]:
    """최근 sec 초 안의 (who, text), 오래된 것부터."""
    now = time.time()
    with _lock:
        items = [d for d in _load() if now - float(d.get("at", 0)) <= sec]
    return [(d["who"], d["text"]) for d in items[-limit:]]


def note(user_name: str = "", sec: float = RECENT_SEC, skip_current: bool = True) -> str:
    """AI 에 붙일 한 줄 ('[10분 안에 나눈 대화 — 참고: ...]'). 없으면 "".
    skip_current: 맨 끝의 사용자 말(지금 막 한 말)은 빼고."""
    turns = recent(sec)
    if skip_current and turns and turns[-1][0] == "user":
        turns = turns[:-1]
    if not turns:
        return ""
    who = user_name or "사용자"
    lines = [f"{who if w == 'user' else '나'}: {t[:120]}" for w, t in turns]
    return "[10분 안에 나눈 대화 — 참고: " + " / ".join(lines) + "] "


def clear() -> None:
    global _items, _seq
    with _lock:
        _items = []
        _seq += 1
        seq = _seq
    _save([], seq)   # '기록 지워' 뒤에 늦게 끝난 옛 저장이 되살리지 않게


# ------------------------------------------------------------ '기억해 둬' 한 것
def _is_secret(line: str) -> bool:
    import re
    return bool(re.search(r"(비번|비밀번호|패스워드|password|계좌|카드\s*번호|주민|인증\s*번호|otp|\d[\d -]{5,}\d)", line, re.I))


def memo_lines(limit: int = 8) -> list[str]:
    """memo.txt 의 최근 내용 (날짜 뺀 글). 비밀번호·번호처럼 보이는 줄은 뺌."""
    try:
        from config import data_dir
        f = data_dir() / "memo.txt"
        lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    except OSError:
        return []
    out = [ln.split("\t", 1)[-1].strip() for ln in lines if ln.strip()]
    return [ln for ln in out if ln and not _is_secret(ln)][-limit:]


def memo_note(settings: dict | None) -> str:
    """대답 AI 에 붙일 '기억해 달라고 한 것'. 기본은 켜짐(2026-12-16 사용자가 'AI에도 보내기'를 고름).
    설정 memo_to_ai 를 끄면 메모는 이 PC 에만 둠. 비밀번호·계좌 같은 줄은 언제나 빼고 보냄."""
    if settings is None or not settings.get("memo_to_ai", True):
        return ""
    lines = memo_lines()
    if not lines:
        return ""
    return "[기억해 달라고 한 것 — 참고: " + " / ".join(x[:80] for x in lines) + "] "


def _memo_words(phrase: str) -> list[str]:
    t = re.sub(r"(이라고|라고|다고|이란|란)\s*(한|했던|말한)?\s*(거|것)?$", "", (phrase or "").strip())
    t = re.sub(r"(이라고|라고|다고)\s*(한|했던|말한)", " ", t)
    return [w for w in re.split(r"\s+", t) if len(w) >= 2 and w not in ("기억", "메모", "내가", "그거", "이거")]


def memo_forget(phrase: str | None, everything: bool = False) -> list[str]:
    """'기억해 둬' 메모에서 phrase 에 맞는 줄을 지우고, 지운 글들을 돌려줌.
    낱말이 모두 들어 있는 줄만 지움 (엉뚱한 줄을 지우지 않게)."""
    from config import data_dir
    f = data_dir() / "memo.txt"
    try:
        lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    except OSError:
        return []
    words = _memo_words(phrase or "")
    if not everything and not words:
        return []
    keep, gone = [], []
    for ln in lines:
        body = ln.split("\t", 1)[-1].strip()
        squash = body.replace(" ", "")
        if ln.strip() and (everything or all(w.replace(" ", "") in squash for w in words)):
            gone.append(body)
        else:
            keep.append(ln)
    if gone:
        f.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    return gone


def memo_forget_last() -> list[str]:
    """맨 나중에 적은 메모 한 줄을 지우고 [지운 글]. 없으면 []."""
    from config import data_dir
    f = data_dir() / "memo.txt"
    try:
        lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    except OSError:
        return []
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip():
            body = lines[i].split("\t", 1)[-1].strip()
            keep = lines[:i] + lines[i + 1:]
            f.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
            return [body]
    return []


def memo_count_today(now=None) -> int:
    from datetime import datetime as _d
    from config import data_dir
    now = now or _d.now()
    f = data_dir() / "memo.txt"
    try:
        lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    except OSError:
        return 0
    return sum(1 for ln in lines if ln.startswith(f"{now:%m-%d}"))
