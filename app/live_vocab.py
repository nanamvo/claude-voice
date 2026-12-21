"""살아 있는 이름 단어장: 받아쓰기가 이름(유튜버·영상·앱·사람)을 비슷한 소리로 잘못 적어도 맞는 이름을 찾음.

이름은 지훈님이 따로 넣지 않아도 저절로 모임:
  - 지훈님이 가르친 이름 ('윤가놈 기억해'), 고쳐 말한 말 ('아니, 윤가놈')
  - 지금 떠 있는 유튜브 창 제목, 유튜브 화면에 보이는 글자(채널 이름 등), 방금 찾은 영상 제목·채널 이름
  - 설치된 앱·게임 이름, 연락처 이름, 자주 부른 이름
비교는 소리 나는 대로 (자모 단위, 비슷한 소리는 싸게) 해서, '윤관홍'과 '윤가놈'처럼 받아쓰기가 흔히
틀리는 모양을 같은 이름으로 봄. 확실하면 바로 고치고, 애매하면 되물음 (assistant 가 판단).
가르친 이름은 이 PC 안에만 둠 (data_dir()/names.json).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from config import data_dir
from text_utils import _CHO, _JONG, _JUNG, _mk, _syl, normalize, sound_key

log = logging.getLogger("claude-voice")

_lock = threading.Lock()
MAX_TAUGHT = 300

# 이름 자리에 오면 안 되는 흔한 말 (명령·조사·지시어) — 이런 구간은 이름으로 바꾸지 않음
STOP = {
    "유튜브", "유투브", "영상", "동영상", "노래", "음악", "틀어", "틀어줘", "켜", "켜줘", "꺼", "꺼줘", "닫아", "닫아줘",
    "찾아", "찾아줘", "검색", "검색해", "검색해줘", "열어", "열어줘", "보여", "보여줘", "재생", "최신", "새", "거", "것",
    "그거", "이거", "저거", "좀", "해줘", "줘", "앱", "창", "화면", "채널", "라이브", "쇼츠", "보고", "싶어", "다음", "이전",
    "방금", "아까", "잘못", "하나만", "하나", "다", "전부", "모두", "제일", "가장", "오늘", "어제", "지금",
}

# ---------------------------------------------------------------- 소리 비교

_SONOR_JONG = {"", "ㄴ", "ㄹ", "ㅁ", "ㅇ"}


def _h_weaken(s: str) -> str:
    """울림소리 뒤 'ㅎ' 약해짐: '관홍' -> '과농', '전화' -> '저놔' (말을 빨리 하면 이렇게 들림)."""
    out = list(s)
    for i in range(1, len(out)):
        a, b = _syl(out[i - 1]), _syl(out[i])
        if not a or not b or _CHO[b[0]] != "ㅎ":
            continue
        jong = _JONG[a[2]].strip()
        if jong not in _SONOR_JONG:
            continue
        if jong in ("ㄴ", "ㄹ", "ㅁ"):
            out[i - 1] = _mk(a[0], a[1], 0)
            out[i] = _mk(_CHO.index(jong), b[1], b[2])
        else:
            out[i] = _mk(_CHO.index("ㅇ"), b[1], b[2])
    return "".join(out)


def phon(text: str) -> list[str]:
    """비교용 소리 조각 목록 (초성·중성·종성 표시를 붙여서 자리별로 비교)."""
    key = _h_weaken(sound_key(text))
    out: list[str] = []
    for ch in key:
        s = _syl(ch)
        if not s:
            if ch.strip():
                out.append("x" + ch.lower())
            continue
        out.append("c" + _CHO[s[0]])
        out.append("v" + _JUNG[s[1]])
        j = _JONG[s[2]].strip()
        if j:
            out.append("j" + j)
    return out


# 받아쓰기가 흔히 섞는 소리: 바꾸는 값을 싸게
_CHEAP = [
    {"vㅏ", "vㅘ"}, {"vㅓ", "vㅝ"}, {"vㅔ", "vㅞ", "vㅖ", "vㅐ"}, {"vㅗ", "vㅜ"}, {"vㅡ", "vㅜ"}, {"vㅣ", "vㅟ", "vㅢ"},
    {"vㅕ", "vㅓ"}, {"vㅛ", "vㅗ"}, {"vㅠ", "vㅜ"}, {"vㅑ", "vㅏ"},
    {"jㅇ", "jㅁ", "jㄴ"}, {"jㄱ", "jㄷ", "jㅂ"},
    {"cㄱ", "cㅋ", "cㄲ"}, {"cㄷ", "cㅌ", "cㄸ"}, {"cㅂ", "cㅍ", "cㅃ"}, {"cㅈ", "cㅊ", "cㅉ"}, {"cㅅ", "cㅆ"},
    {"cㄴ", "cㄹ"}, {"cㅇ", "cㅎ"},
]


def _cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    for g in _CHEAP:
        if a in g and b in g:
            return 0.45
    if a[0] == b[0]:
        return 0.85
    return 1.0


def _indel(x: str) -> float:
    # 받침이나 'ㅇ'(소리 없는 첫소리)이 붙거나 빠지는 건 흔함
    return 0.5 if x[0] == "j" or x == "cㅇ" else 1.0


def sound_sim(a: str, b: str) -> float:
    """두 말이 소리로 얼마나 비슷한지 0~1."""
    pa, pb = phon(a), phon(b)
    if not pa or not pb:
        return 0.0
    if pa == pb:
        return 1.0
    prev = [0.0]
    for y in pb:
        prev.append(prev[-1] + _indel(y))
    for x in pa:
        cur = [prev[0] + _indel(x)]
        for j, y in enumerate(pb, 1):
            cur.append(min(prev[j] + _indel(x), cur[j - 1] + _indel(y), prev[j - 1] + _cost(x, y)))
        prev = cur
    return max(0.0, 1.0 - prev[-1] / max(len(pa), len(pb)))


# ---------------------------------------------------------------- 가르친 이름

def _file() -> Path:
    return data_dir() / "names.json"


def taught() -> list[str]:
    try:
        d = json.loads(_file().read_text("utf-8"))
        return [str(x.get("name", "")) for x in d if isinstance(x, dict) and x.get("name")]
    except (OSError, ValueError):
        return []


def teach(name: str) -> bool:
    """이름 하나를 기억 (이 PC 안에만). 새 이름이면 True."""
    name = " ".join(str(name or "").split()).strip(" .,!?'\"")
    if not 2 <= len(name.replace(" ", "")) <= 20 or name in STOP:
        return False
    with _lock:
        try:
            d = json.loads(_file().read_text("utf-8"))
            d = [x for x in d if isinstance(x, dict)]
        except (OSError, ValueError):
            d = []
        for x in d:
            if x.get("name") == name:
                x["count"], x["at"] = x.get("count", 1) + 1, time.time()
                new = False
                break
        else:
            d.append({"name": name, "count": 1, "at": time.time()})
            new = True
        d = sorted(d, key=lambda x: -x.get("at", 0))[:MAX_TAUGHT]
        p = _file()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(p)
    log.info("이름 기억: %r (새로=%s)", name, new)
    return new


def forget(name: str) -> bool:
    with _lock:
        try:
            d = json.loads(_file().read_text("utf-8"))
        except (OSError, ValueError):
            return False
        left = [x for x in d if isinstance(x, dict) and x.get("name") != name]
        if len(left) == len(d):
            return False
        _file().write_text(json.dumps(left, ensure_ascii=False, indent=1), "utf-8")
    return True


_TEACH = re.compile(
    r"^(?:이름\s*)?['\"]?(.{2,20}?)['\"]?\s*(?:(?:은|는|이|가)\s*)?"
    r"(?:(?:유튜버|채널|가수|게임|사람|친구|이름|노래|프로그램)\s*(?:이름\s*)?(?:이야|야|이에요|예요|이거든|거든|이니까)?\s*)?"
    r"(?:(?:이라는|라는)\s*이름\s*)?(?:을|를)?\s*(?:꼭\s*)?(?:기억해|외워|알아\s*둬|알아\s*놔|기억해\s*둬|외워\s*둬)\s*(?:줘|요|놔|둬)?$")


def teach_request(text: str) -> str | None:
    """'윤가놈 기억해', '윤가놈은 유튜버야 기억해 둬', '윤가놈이라는 이름 외워' -> '윤가놈'. 아니면 None."""
    t = normalize(text)
    if not re.search(r"(기억해|외워|알아\s*둬|알아\s*놔)", t):
        return None
    if not re.search(r"(이름|유튜버|채널|가수|게임|사람|친구|라는|이라는|외워)", t) and len(t.split()) > 2:
        return None   # '내일 회의 3시인 거 기억해' 같은 메모는 메모 기능이 맡음
    m = _TEACH.match(t)
    if not m:
        return None
    name = re.sub(r"(?:이라는|라는|이라고|라고)$", "", m.group(1).strip()).strip()
    name = re.sub(r"(?:은|는|을|를)$", "", name) if len(name) > 3 else name
    if not name or name in STOP or len(name.replace(" ", "")) < 2:
        return None
    return name


# ---------------------------------------------------------------- 화면·검색에서 이름 모으기

_TITLE_SPLIT = re.compile(r"[|│/·•:\-–—~#,!?()\"'“”‘’]+")


def names_from_title(title: str) -> list[str]:
    """영상·창 제목에서 이름이 될 만한 조각: [대괄호] 속, 구분자로 나뉜 짧은 조각."""
    out: list[str] = []
    title = re.sub(r"\s*[-–]\s*YouTube\b.*$", "", title or "", flags=re.I)
    for m in re.finditer(r"[\[【〔<〈「『](.{2,20}?)[\]】〕>〉」』]", title):
        out.append(m.group(1).strip())
    for part in _TITLE_SPLIT.split(re.sub(r"[\[【〔<〈「『].{0,20}?[\]】〕>〉」』]", " ", title)):
        part = " ".join(part.split())
        if 2 <= len(part.replace(" ", "")) <= 14 and len(part.split()) <= 3:
            out.append(part)
    return [x for x in dict.fromkeys(out) if x and x not in STOP]


_screen: dict = {"at": 0.0, "names": []}


def remember_screen(texts: list[str]) -> None:
    """유튜브 화면에서 읽은 글자 (채널 이름·영상 제목). 몇 분만 씀 (화면이 바뀌니까)."""
    names: list[str] = []
    for t in texts or []:
        t = " ".join(str(t).split())
        if not t or len(t) > 60 or re.search(r"(조회수|구독자|\d+\s*(?:분|시간|일|주|개월|년)\s*전|^\d)", t):
            if t and "조회수" in t:
                names += names_from_title(t.split(" 조회수")[0])
            continue
        if 2 <= len(t.replace(" ", "")) <= 14 and len(t.split()) <= 3:
            names.append(t)
        else:
            names += names_from_title(t)
    _screen["at"], _screen["names"] = time.time(), list(dict.fromkeys(names))[:120]


def screen_names(max_age: float = 300.0) -> list[str]:
    return list(_screen["names"]) if time.time() - _screen["at"] < max_age else []


def youtube_window_names() -> list[str]:
    """떠 있는 유튜브 창 제목에서 이름 (창 제목 중 유튜브 것만 씀: 메일 제목 같은 다른 창은 보지 않음)."""
    try:
        import winctl
        out: list[str] = []
        for w in winctl.windows():
            low = w.title.lower()
            if w.exe in winctl.BROWSERS and ("youtube" in low or "유튜브" in low):
                import actions
                out += names_from_title(actions.youtube_title_of(w.title))
        return out
    except Exception:  # noqa: BLE001
        return []


def search_names() -> list[str]:
    """방금 유튜브에서 찾은 영상 제목·채널 이름."""
    try:
        import actions
        out = list(getattr(actions, "last_channels", []) or [])
        for _, t in (getattr(actions, "last_candidates", []) or [])[:5]:
            out += names_from_title(t)
        return out
    except Exception:  # noqa: BLE001
        return []


def gather(extra: list[str] | None = None) -> list[str]:
    """지금 쓸 이름 전부 (가르친 이름이 맨 앞). 겹친 건 뺌."""
    names: list[str] = list(taught())
    try:
        import voice_learn
        names += voice_learn.hint_words(40)
    except Exception:  # noqa: BLE001
        pass
    names += screen_names() + youtube_window_names() + search_names() + list(extra or [])
    return [n for n in dict.fromkeys(" ".join(str(n).split()) for n in names) if n and n not in STOP]


def keyterms(limit: int = 15) -> list[str]:
    """받아쓰기(Deepgram)에 미리 알려 줄 이름: 가르친 이름 > 유튜브 창·화면·검색에 보인 이름.
    창 제목은 유튜브 것만, 사람이 따로 적은 글(메모 등)은 넣지 않음."""
    out = taught()[:limit]
    for n in youtube_window_names() + search_names() + screen_names():
        if len(out) >= limit:
            break
        if 2 <= len(n.replace(" ", "")) <= 12 and n not in out:
            out.append(n)
    return out[:limit]


# ---------------------------------------------------------------- 이름 맞추기

_JOSA_TAIL = re.compile(r"(?:이라는|라는|이랑|랑|에서|으로|로|의|이|가|은|는|을|를|도|만|꺼|거|껏|님)$")


# 이름 바로 뒤에 오면 '이름'이라는 표시 (윤가놈 영상, 침착맨 방송) — 이때만 묻지 않고 바로 고침
NAME_NEXT = {"영상", "영상들", "채널", "방송", "라이브", "생방", "생방송", "최신", "최신영상", "신작", "쇼츠", "클립", "노래",
             "브이로그", "편", "님", "거", "꺼", "먹방", "다시보기", "하이라이트", "플레이", "컨텐츠", "콘텐츠", "유튜브",
             "새영상", "새", "레전드", "모음", "근황"}
# 바로 뒤에 오면 앞말은 이름이 아니라 동사·때를 나타내는 말 (잠들 때, 날로 먹는)
VERB_NEXT = {"때", "때는", "때도", "면", "고", "서", "듯", "듯이", "수", "적", "중", "중에", "동안", "전", "전에", "후", "후에",
             "뒤", "뒤에", "만큼", "대로", "먹는", "먹은", "하는", "했던", "할", "된", "되는", "듣는", "보는", "좋은",
             "듣던", "보던", "하던", "먹던", "있는", "없는", "같은", "같이", "처럼"}


def _rej_file() -> Path:
    return data_dir() / "names_no.json"


def rejected() -> set[tuple[str, str]]:
    try:
        d = json.loads(_rej_file().read_text("utf-8"))
        return {(str(a), str(b)) for a, b in d if a and b}
    except (OSError, ValueError, TypeError):
        return set()


def reject(heard: str, name: str) -> None:
    """'아니'라고 하신 맞춤은 다시 묻지 않음 (이 PC 안에만)."""
    pairs = list(rejected() | {(heard, name)})[-300:]
    with _lock:
        p = _rej_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(pairs, ensure_ascii=False), "utf-8")


def _need(name: str) -> float:
    n = len(name.replace(" ", ""))
    return 0.9 if n <= 2 else (0.78 if n == 3 else 0.74)


def snap(phrase: str, names: list[str], sure: float = 0.82) -> dict | None:
    """말한 구간 중 이름과 소리가 비슷한 곳을 찾음.
    돌려주는 값: {'text': 바꾼 문장, 'heard': 들은 구간, 'name': 이름, 'score': 점수, 'sure': 확실한지} 또는 None."""
    phrase = " ".join((phrase or "").split())
    toks = phrase.split()
    if not toks or not names:
        return None
    flat = phrase.replace(" ", "")
    no = rejected()
    best = None
    for name in names:
        n2 = name.replace(" ", "")
        if len(n2) < 2 or not re.search(r"[가-힣A-Za-z]", n2):
            continue
        if n2 in flat:
            if name in phrase or len(n2) < 3:
                return None     # 이미 맞는 이름이 들어 있음
            # '윤가 놈', '더지 랜드' — 받아쓰기가 이름 가운데를 띄어 씀 -> 붙여서 그 이름으로
            for size in range(2, min(4, len(toks)) + 1):
                for i in range(0, len(toks) - size + 1):
                    joined = "".join(toks[i:i + size])
                    if joined.startswith(n2) and len(joined) - len(n2) <= 3 and not toks[i].startswith(n2):
                        tail = joined[len(n2):]
                        new = toks[:i] + [name + tail] + toks[i + size:]
                        return {"text": " ".join(new), "heard": " ".join(toks[i:i + size]), "name": name,
                                "score": 1.0, "sure": True}
            return None
        k = len(name.split())
        for size in sorted({k, k + 1, max(1, k - 1)}):
            for i in range(0, len(toks) - size + 1):
                span = toks[i:i + size]
                if any(t in STOP for t in span):
                    continue
                nxt = toks[i + size] if i + size < len(toks) else ""
                if nxt in VERB_NEXT:
                    continue
                joined = "".join(span)
                core = _JOSA_TAIL.sub("", joined) if len(joined) > 2 else joined
                tail = joined[len(core):]
                if not core or abs(len(core) - len(n2)) > max(1, len(n2) // 2):
                    continue
                if (core, name) in no:
                    continue
                s = sound_sim(core, n2)
                slack = 0.08 if size <= k else 0.0       # 여러 낱말을 붙인 구간은 더 깐깐하게
                if s >= _need(n2) - slack and (best is None or s > best["score"]):
                    best = {"i": i, "size": size, "heard": core, "name": name, "tail": tail, "score": s,
                            "named": (i + size == len(toks) and i == 0) or nxt in NAME_NEXT
                            or tail in ("님", "거", "꺼", "의", "이랑", "랑")}
    if not best:
        return None
    new = toks[:best["i"]] + [best["name"] + best["tail"]] + toks[best["i"] + best["size"]:]
    return {"text": " ".join(new), "heard": best["heard"], "name": best["name"], "score": round(best["score"], 3),
            "sure": best["named"] and best["score"] >= max(sure, _need(best["name"]) + 0.06)}
