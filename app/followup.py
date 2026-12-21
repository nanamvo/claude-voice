"""방금 한 일에 이어 짧게 하는 말: '반대로', '두 번 더', '10초 더', '더 앞으로', '너무 작아', '아까처럼'.

방금 한 일(볼륨·영상 넘기기·다음 곡·밝기)을 보고 풀어 줌. 3분 넘게 지났으면 풀지 않음.
(최근 대화를 보고 짧은 말을 해석하는 생각은 isair/jarvis README 를 참고 — 그 코드는 쓰지 않음)
"""
from __future__ import annotations

import re
import time

from text_utils import normalize

FRESH = 180.0
_N = {"두": 2, "세": 3, "네": 4, "다섯": 5, "2": 2, "3": 3, "4": 4, "5": 5, "한": 1, "1": 1}
_AGAIN = re.compile(r"^(?:다시|다시\s*해|다시\s*해\s*줘|또|또\s*해|또\s*해\s*줘|아까처럼|아까\s*처럼|똑같이|똑같이\s*해\s*줘|"
                    r"한\s*번\s*더\s*해(?:\s*줘)?|같은\s*걸로|그대로\s*한\s*번\s*더)$")
_TIMES = re.compile(r"^(두|세|네|다섯|[1-5])\s*번\s*(?:더|만\s*더)(?:\s*해(?:\s*줘)?)?$")
_FLIP = re.compile(r"^(?:아니\s*)?(?:반대로|거꾸로|반대|반대로\s*해(?:\s*줘)?|거꾸로\s*해(?:\s*줘)?)$")
_SEEK = re.compile(r"^(?:조금|좀|더|조금\s*더|좀\s*더|한\s*번\s*더)?\s*(앞으로|뒤로)(?:\s*더)?(?:\s*가(?:\s*줘)?|\s*감아(?:\s*줘)?)?$")
_SEC_MORE = re.compile(r"^(\d{1,3})\s*초\s*(?:만\s*)?더$")
_TOO_SMALL = re.compile(r"^(?:소리가\s*)?(?:너무\s*)?(?:작아|작다|작네|작은데|안\s*들려|잘\s*안\s*들려)$")
_ONE_MORE = re.compile(r"^(?:하나\s*더|한\s*개\s*더|하나만\s*더)$")


def _intent(kind, params):
    from commands import Intent
    return Intent(kind, dict(params))


def flip(kind: str, params: dict):
    p = dict(params)
    if kind in ("volume", "brightness", "yt_speed") and p.get("dir") in ("up", "down"):
        p["dir"] = "down" if p["dir"] == "up" else "up"
        return _intent(kind, p)
    if kind == "yt_key":
        sw = {"l": "j", "j": "l", "right": "left", "left": "right", ".": ",", ",": "."}
        keys = p.get("keys") or []
        if keys and all(k in sw for k in keys):
            p["keys"] = [sw[k] for k in keys]
            if p.get("say"):
                p["say"] = p["say"].replace("앞으로", "\0").replace("뒤로", "앞으로").replace("\0", "뒤로")
            return _intent(kind, p)
    if kind == "media" and p.get("cmd") in ("next", "prev"):
        p["cmd"] = "prev" if p["cmd"] == "next" else "next"
        return _intent(kind, p)
    return None


def resolve(text: str, last, now: float | None = None) -> list:
    """방금 한 일에 이은 짧은 말이면 할 일 목록, 아니면 []. last = (kind, params, text, at)."""
    if not last:
        return []
    now = now or time.time()
    if now - float(last[3]) > FRESH:
        return []
    kind, params = last[0], dict(last[1])
    n = normalize(text).strip(" .!?~")
    if not n:
        return []
    if _AGAIN.match(n):
        return [_intent(kind, params)]
    m = _TIMES.match(n)
    if m:
        return [_intent(kind, params)] * min(_N.get(m.group(1), 1), 5)
    if _FLIP.match(n):
        f = flip(kind, params)
        return [f] if f else []
    if kind == "yt_key" and (params.get("keys") or [None])[0] in ("l", "j"):
        m = _SEEK.match(n)
        if m:
            p = dict(params)
            forward = m.group(1) == "앞으로"
            p["keys"] = ["l" if forward else "j"] * len(params.get("keys") or ["l"])
            p["say"] = "10초 앞으로 갔어요." if forward else "10초 뒤로 갔어요."
            return [_intent(kind, p)]
        m = _SEC_MORE.match(n)
        if m:
            times = max(1, min(int(m.group(1)) // 10, 6))
            way = "앞으로" if (params.get("keys") or ["l"])[0] == "l" else "뒤로"
            p = dict(params, times=times, say=f"{times * 10}초 {way} 갔어요.")
            return [_intent(kind, p)]
    if kind == "volume" and _TOO_SMALL.match(n):
        return [_intent("volume", {"dir": "up", "amount": 10})]
    if kind == "media" and params.get("cmd") in ("next", "prev") and _ONE_MORE.match(n):
        return [_intent(kind, params)]
    return []
