"""대화·실행 기억 (이 PC 안에만 저장).

비서가 직접 한 일(튼 영상, 검색, 연 앱·사이트, 물어본 것)만 적어 둡니다. 화면이나 다른 프로그램을
몰래 살펴서 모으지 않습니다. 파일: %APPDATA%\\ClaudeVoice\\history.json
'아까 보던 영상 다시', '어제 찾던 거', '그거 다시', '어제 뭐 찾았지?' 에 씁니다.
'기록 지워' / '기억 다 지워' 로 지웁니다. 30일 지난 것과 300개 넘는 것은 저절로 지워집니다.

빠르게 하려고: 처음 한 번만 파일을 읽어 메모리에 두고, 저장은 뒤에서 따로 합니다 (말하기를 막지 않음).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from text_utils import normalize, similarity

log = logging.getLogger("history")

MAX_ITEMS = 300
KEEP_DAYS = 30

# 다시 할 수 있는 종류
REPLAYABLE = ("youtube", "search", "shop", "open_site", "open_app", "web_answer", "image", "chat")

KIND_WORDS = {
    "youtube": ("영상", "동영상", "유튜브", "노래", "음악", "뮤비", "브이로그"),
    "search": ("검색", "찾던", "찾았던", "찾은", "찾아본", "검색한", "검색했던"),
    "shop": ("쇼핑", "쿠팡", "상품", "물건", "장바구니"),
    "open_app": ("앱", "어플", "프로그램", "게임"),
    "open_site": ("사이트", "홈페이지", "페이지"),
    "image": ("사진", "이미지", "그림"),
    "chat": ("물어본", "물어봤던", "질문", "대답", "얘기", "이야기", "말한", "말했던"),
}
# '찾던 거'는 검색·쇼핑·사진·검색해서 알려준 것 모두
FIND_KINDS = ("search", "web_answer", "shop", "image", "youtube")

_lock = threading.Lock()
_items: list[dict] | None = None
_save_timer: threading.Timer | None = None


def _path():
    from config import data_dir
    return data_dir() / "history.json"


def _load() -> list[dict]:
    global _items
    if _items is None:
        try:
            data = json.loads(_path().read_text(encoding="utf-8"))
            _items = [d for d in data if isinstance(d, dict) and d.get("kind") and d.get("at")]
        except FileNotFoundError:
            _items = []
        except Exception:  # noqa: BLE001
            log.warning("기억 파일을 못 읽어서 새로 시작해요")
            _items = []
        _prune()
    return _items


def _prune() -> None:
    cut = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    _items[:] = [d for d in _items if d.get("at", "") >= cut][-MAX_ITEMS:]


def _save_now() -> None:
    global _save_timer
    with _lock:
        _save_timer = None
        data = list(_items or [])
    try:
        p = _path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(p)
    except Exception:  # noqa: BLE001
        log.exception("기억 저장 실패")


def _save_later(delay: float = 1.0) -> None:
    global _save_timer
    with _lock:
        if _save_timer is not None:
            return
        _save_timer = threading.Timer(delay, _save_now)
        _save_timer.daemon = True
        _save_timer.start()


def enabled(settings: dict | None) -> bool:
    return bool((settings or {}).get("remember_history", True))


def add(kind: str, said: str, title: str = "", target: str = "", extra: dict | None = None,
        settings: dict | None = None, now: datetime | None = None) -> None:
    """한 일 하나를 적어 둠. 같은 일을 바로 또 하면 시각만 새로 고침."""
    if not enabled(settings) or not kind:
        return
    item = {"at": (now or datetime.now()).isoformat(timespec="seconds"), "kind": kind,
            "said": (said or "")[:200], "title": (title or "")[:120], "target": (target or "")[:500]}
    if extra:
        item.update({k: (v[:400] if isinstance(v, str) else v) for k, v in extra.items()})
    with _lock:
        items = _load()
        if items and items[-1].get("kind") == kind and items[-1].get("target") == item["target"] \
                and items[-1].get("title") == item["title"]:
            items[-1] = item
        else:
            items.append(item)
        _prune()
    _save_later()


def clear(kinds: tuple[str, ...] | None = None) -> int:
    """기억 지우기. 지운 개수. 파일도 바로 고침 (대기 중인 저장도 같은 내용)."""
    global _save_timer
    with _lock:
        items = _load()
        before = len(items)
        items[:] = [d for d in items if kinds and d.get("kind") not in kinds]
        n = before - len(items)
        if _save_timer is not None:
            _save_timer.cancel()
            _save_timer = None
    _save_now()
    return n


def items() -> list[dict]:
    with _lock:
        return list(_load())


def count() -> int:
    return len(items())


def reset_cache() -> None:
    """테스트용: 다음에 파일을 다시 읽음."""
    global _items
    with _lock:
        _items = None


# ---------------------------------------------------------------- 말 알아듣기
WHEN_RE = r"(아까|방금|조금 전|좀 전|아까 전|어제|그저께|그제|엊그제|오늘|지난번|저번|이전에|전에|최근)"
DID_RE = (r"(보던|봤던|본|보고 있던|틀었던|튼|듣던|들었던|찾던|찾았던|찾은|찾아본|검색한|검색했던|"
          r"열었던|연|켰던|켠|했던|한|물어본|물어봤던|말한|말했던|하던)")
AGAIN_RE = r"(다시|또|한 번 더|한번 더|다시 한번|다시 한 번|이어서)"
ACT_RE = r"(틀어|켜|열어|보여|찾아|검색|해|재생|띄워|알려|말해|들려)"
ASK_RE = r"(뭐였|뭐 였|뭐였지|뭐 봤|뭐 찾|뭐 했|뭐 틀|뭐 검색|뭐 물어|뭐더라|뭐 더라|뭐였더라|뭘 봤|뭘 찾|뭘 했|뭐야)"


@dataclass
class Recall:
    when: str = ""        # 아까 / 어제 / 오늘 / 그저께 / "" (언제든)
    kinds: tuple = ()     # 찾을 종류 (비면 다시 할 수 있는 것 전부)
    words: str = ""       # 그 밖에 남은 낱말 ('유희왕' 같은)
    ask: bool = False     # True: 무엇이었는지 말만 / False: 다시 하기


def parse(t: str) -> Recall | None:
    """'아까 보던 영상 다시 틀어 줘', '어제 찾던 거', '그거 다시', '어제 뭐 찾았지' -> Recall."""
    t = normalize(t)
    if not t:
        return None
    if re.search(r"(일정|약속|스케줄|캘린더|회의|미팅)", t) and not re.search(r"(했|봤|본|찾았|찾던|열었|말했|틀었|들은|다시)", t):
        return None     # '오늘 일정 뭐야'는 내가 한 일이 아니라 캘린더 묻기
    when_m = re.search(WHEN_RE, t)
    did_m = re.search(r"(^|\s)" + DID_RE + r"(\s|$)", t)
    again = re.search(AGAIN_RE, t)
    ask = bool(re.search(ASK_RE, t)) or bool(re.search(r"(했|봤|찾았|틀었|물어봤|검색했|열었|켰)(지|더라|었지|나)\s*$", t))
    ref = re.search(r"(^|\s)(그거|그것|그 영상|그 노래|방금 거|방금 것|아까 거|아까 것|방금 그거|아까 그거)(\s|$)", t)
    thing = re.search(r"(^|\s)(거|것)(\s|$|을|를|은|는|좀)", t) or any(
        w in t for words in KIND_WORDS.values() for w in words if w not in ("검색", "질문", "대답"))
    if not ((ref and again) or (when_m and ask) or (when_m and did_m and (again or thing))):
        return None
    when = when_m.group(1) if when_m else "아까"
    when = {"방금": "아까", "조금 전": "아까", "좀 전": "아까", "아까 전": "아까", "그제": "그저께",
            "엊그제": "그저께", "지난번": "", "저번": "", "이전에": "", "전에": "", "최근": ""}.get(when, when)
    kinds: list[str] = []
    for k, words in KIND_WORDS.items():
        if any(w in t for w in words):
            kinds.append(k)
    # '아까 말한 거 다시 틀어 줘' — '말한'은 내가 말로 시킨 것: 틀어/재생/들려 달라면 영상·노래
    if kinds == ["chat"] and re.search(r"(틀어|재생|들려|켜 ?줘|보여)", t) and not re.search(r"(말해|알려|대답)", t):
        kinds = ["youtube"]
    if ask and not kinds:
        if re.search(r"(찾|검색)", t):
            kinds.append("search")
        elif re.search(r"(봤|본|틀)", t):
            kinds += ["youtube", "image"]
        elif re.search(r"(열었|켰|켠|연 )", t):
            kinds += ["open_app", "open_site"]
        elif re.search(r"(물어|말했|얘기)", t):
            kinds.append("chat")
    if "search" in kinds:   # '찾던'은 검색만이 아니라 찾아서 알려준 것·쇼핑·사진도
        kinds += [k for k in FIND_KINDS if k not in kinds]
    rest = t
    for pat in (WHEN_RE, DID_RE, AGAIN_RE, ACT_RE + r"\S*", ASK_RE + r"\S*",
                r"(그거|그것|거|것|좀|나한테|줘|줄래|봐|요|지|더라|이었|였)"):
        rest = re.sub(pat, " ", rest)
    for words in KIND_WORDS.values():
        for w in words:
            rest = rest.replace(w, " ")
    rest = re.sub(r"(^|\s)(을|를|은|는|이|가|에서|에|도|하고|랑|이랑|가지고|서|해서|에서 본)(?=\s|$)", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip()
    return Recall(when=when, kinds=tuple(dict.fromkeys(kinds)), words=rest if len(rest) >= 2 else "", ask=ask)


def _in_window(at: str, when: str, now: datetime) -> bool:
    try:
        d = datetime.fromisoformat(at)
    except ValueError:
        return False
    if when == "아까":
        return now - d <= timedelta(hours=6)
    if when == "오늘":
        return d.date() == now.date()
    if when == "어제":
        return d.date() == (now - timedelta(days=1)).date()
    if when == "그저께":
        return d.date() == (now - timedelta(days=2)).date()
    return True


def find(r: Recall, now: datetime | None = None, limit: int = 3) -> list[dict]:
    """조건에 맞는 기록, 최근 것부터."""
    now = now or datetime.now()
    kinds = r.kinds or REPLAYABLE
    cands = [d for d in reversed(items()) if d.get("kind") in kinds and _in_window(d["at"], r.when, now)]
    if r.ask and not r.kinds:
        cands = [d for d in cands if d.get("kind") != "chat"] or cands
    if r.words:
        w = normalize(r.words)

        def score(d):
            hay = normalize(" ".join([d.get("title", ""), d.get("said", ""), d.get("target", "")]))
            if w in hay:
                return 1.0
            return max([similarity(w, part) for part in hay.split()] + [similarity(w, hay)])
        scored = [(score(d), d) for d in cands]
        good = [d for s, d in scored if s >= 0.6]
        if good:
            cands = good
    # 같은 것이 여러 번 있으면 한 번만
    seen, out = set(), []
    for d in cands:
        key = (d.get("kind"), d.get("target") or d.get("title"))
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
        if len(out) >= limit:
            break
    return out


KIND_LABEL = {"youtube": "영상", "search": "검색", "shop": "쇼핑 검색", "open_site": "사이트",
              "open_app": "프로그램", "web_answer": "찾아본 것", "image": "사진", "chat": "질문",
              "screen": "화면 질문"}


def label(d: dict) -> str:
    """말로 읽을 짧은 이름: '유희왕 마스터 듀얼 영상'."""
    title = (d.get("title") or d.get("said") or "").strip()
    k = d.get("kind", "")
    if k in ("youtube", "image") and title:
        return f"{title} {KIND_LABEL[k]}"
    if k in ("search", "shop", "web_answer") and title:
        return f"{title} 검색"
    return title or KIND_LABEL.get(k, "그거")


def when_said(d: dict, now: datetime | None = None) -> str:
    now = now or datetime.now()
    try:
        at = datetime.fromisoformat(d["at"])
    except (KeyError, ValueError):
        return ""
    if at.date() == now.date():
        mins = int((now - at).total_seconds() // 60)
        if mins < 2:
            return "방금"
        if mins < 60:
            return f"{mins}분 전"
        return f"오늘 {at.hour % 12 or 12}시쯤" if at.hour else "오늘"
    if at.date() == (now - timedelta(days=1)).date():
        return "어제"
    if at.date() == (now - timedelta(days=2)).date():
        return "그저께"
    return f"{at.month}월 {at.day}일"




_DAY_NAMES = {"youtube": ("영상", "번"), "open_app": ("프로그램", "번 열었고"), "open_site": ("사이트", "번 열었고"),
              "search": ("검색", "번"), "web_answer": ("찾아서 물어본 것", "번"), "chat": ("대화", "번"),
              "image": ("사진 찾기", "번"), "shop": ("쇼핑 검색", "번"), "screen": ("화면 보고 답하기", "번")}


def day_summary(day: str = "오늘", now: datetime | None = None, memos: int = 0) -> str:
    """'오늘 뭐 했어' 대답: 종류별 횟수 몇 개와 마지막에 한 일 하나. 기록이 없으면 빈 글."""
    from datetime import timedelta
    now = now or datetime.now()
    date = (now - timedelta(days=1)).date() if day == "어제" else now.date()
    todays = []
    for d in items():
        try:
            if datetime.fromisoformat(d["at"]).date() == date:
                todays.append(d)
        except (KeyError, ValueError):
            continue
    if not todays and not memos:
        return ""
    counts: dict[str, int] = {}
    for d in todays:
        counts[d.get("kind", "")] = counts.get(d.get("kind", ""), 0) + 1
    parts = []
    for k, n in sorted(counts.items(), key=lambda kv: -kv[1])[:3]:
        name = _DAY_NAMES.get(k, (KIND_LABEL.get(k, "다른 일"), "번"))[0]
        parts.append(f"{name} {n}번")
    if memos:
        parts.append(f"메모 {memos}개")
    out = f"{day}은 " + ", ".join(parts) + " 하셨어요."
    if todays:
        last = todays[-1]
        try:
            at = datetime.fromisoformat(last["at"])
            hh = at.hour % 12 or 12
            ampm = "오전" if at.hour < 12 else "오후"
            out += f" 마지막은 {ampm} {hh}시쯤 {label(last)}였어요."
        except (KeyError, ValueError):
            pass
    return out
