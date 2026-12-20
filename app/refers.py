"""앞 차례를 가리키는 말 풀기 + 붙어 들어온 짧은 명령 나누기.

- "그거 꺼", "아까 그 창 위로", "그 창 크게", "그거 내려줘": 방금 다룬 대상(창·앱·영상)으로.
- "멈춰 다음", "꺼 꺼", "다음 다음": 짧은 말이 끝점 판단에서 하나로 붙은 것 -> 나눠서 / 겹친 건 하나로.
"""
from __future__ import annotations

import re
import time

from text_utils import normalize

FRESH_REF = 30 * 60      # '그거/아까 그 창'이 가리킬 수 있는 시간
FRESH_BARE = 120         # 대상 없이 '꺼'만 했을 때 방금 그걸로 칠 시간

REF_WORDS = {"아까", "방금", "조금", "좀", "전", "전에", "마지막", "마지막에", "그", "저", "이", "그거", "저거", "이거",
             "그것", "저것", "이것", "그걸", "저걸", "이걸", "그건", "이건", "저건", "거", "것", "꺼", "창", "앱", "어플",
             "프로그램", "화면", "탭", "은", "는", "을", "를", "이", "가", "에", "연", "켠", "띄운", "튼", "틀었던", "봤던",
             "보던", "열었던", "켰던", "본", "그창", "그앱", "아까그", "방금그", "그거는", "그거를", "그창을", "그창은"}
_STRONG = re.compile(r"(아까|방금|그거|저거|그것|저것|그걸|그건|(?:^|\s)[그저]\s*(?:창|앱|거|프로그램|화면|탭)|그창|그앱)")
_ACTS = [
    ("close", re.compile(r"^(꺼|꺼줘|꺼요|끄자|끄고|닫아|닫아줘|닫자|종료|종료해|없애|없애줘|치워|치워줘)$")),
    ("front", re.compile(r"^(위로|앞으로|띄워|띄워줘|올려|올려줘|보여줘|가져와|가져와줘|다시\s*보여줘)$")),
    ("min", re.compile(r"^(내려|내려줘|숨겨|숨겨줘|최소화|최소화해|최소화해줘)$")),
    ("max", re.compile(r"^(크게|크게해|크게해줘|최대화|최대화해|최대화해줘|전체화면|키워|키워줘)$")),
]
_VERB_TAIL = re.compile(r"(줘|줘요|주세요|해|해줘|해요|봐|라)$")


def ref_only(name: str) -> bool:
    """대상 이름이 '아까 그', '그', '방금 그거' 처럼 가리키는 말뿐이면 True."""
    toks = normalize(name or "").split()
    return bool(toks) and all(t in REF_WORDS for t in toks)


def _act_of(tokens: list[str]) -> tuple[str, list[str]]:
    """끝 한두 낱말에서 할 일 ('꺼', '위로 올려', '크게 해 줘'). 같은 할 일 낱말은 앞에서도 뺌."""
    for n in (3, 2, 1):
        if len(tokens) < n:
            continue
        chunk = "".join(tokens[-n:])
        for act, rx in _ACTS:
            if rx.match(chunk):
                rest = [t for t in tokens[:-n] if not rx.match(t)]
                return act, rest
    return "", tokens


def collapse(text: str) -> str:
    """'꺼 꺼', '닫아 닫아' -> '꺼' (짧은 말이 겹쳐 들어온 것)."""
    toks = normalize(text).split()
    return toks[0] if len(toks) >= 2 and len(set(toks)) == 1 else text


def _intent(act: str, name: str):
    from commands import Intent
    if act == "close":
        return Intent("close_app", {"name": name})
    if act == "front":
        return Intent("switch_window", {"name": name, "front": True})
    return Intent("window", {"op": act, "name": name})


def resolve(text: str, intent, last: dict | None, now: float | None = None):
    """가리키는 말을 방금 대상으로 바꾼 할 일. 못 풀면 None (원래대로)."""
    now = now or time.time()
    if not last or not last.get("name"):
        return None
    age = now - float(last.get("at") or 0)
    if age > FRESH_REF:
        return None
    target = str(last["name"])
    k, p = intent.kind, dict(intent.params)
    if k in ("switch_window", "window", "close_app") and "name" in p and ref_only(p.get("name", "")):
        p["name"] = target
        from commands import Intent
        return Intent(k, p)
    from commands import canonical_endings, strip_disfluency
    n = normalize(canonical_endings(strip_disfluency(text)))
    if k not in ("chat", "image_close") or not n:
        return None
    toks = n.split()
    if len(toks) > 5:
        return None
    act, rest = _act_of(toks)
    if not act:
        return None
    if not all(t in REF_WORDS for t in rest):
        return None                      # '소리 크게' 처럼 다른 대상이 있으면 아님
    strong = bool(_STRONG.search(n))
    if k == "image_close" and not ("창" in n and strong):
        return None
    if not strong and (rest or age > FRESH_BARE):
        return None                      # 대상도 가리키는 말도 없는 '꺼'는 바로 전 일 뒤에만
    return _intent(act, target)


# ------------------------------------------------------------------ 붙어 들어온 짧은 명령
SPLIT_KINDS = {"media", "volume", "mute", "window"}


def split_short(text: str, parse_fn) -> list:
    """'멈춰 다음' -> [멈춰, 다음] / '꺼 꺼' -> '꺼' 하나 / '다음 다음' -> [다음, 다음]. 못 나누면 []."""
    toks = normalize(text).split()
    if not 2 <= len(toks) <= 4:
        return []
    # 같은 말 되풀이 ('꺼 꺼', '멈춰 멈춰') — '다음 다음'은 두 번 넘김
    if len(set(toks)) == 1:
        one = parse_fn(toks[0])
        if one.kind == "media" and one.params.get("cmd") in ("next", "prev"):
            return [one] * min(len(toks), 3)
        return [one] if one.kind != "chat" else []
    for i in range(1, len(toks)):
        a, b = parse_fn(" ".join(toks[:i])), parse_fn(" ".join(toks[i:]))
        if a.kind in SPLIT_KINDS and b.kind in SPLIT_KINDS:
            return [a, b]
    return []
