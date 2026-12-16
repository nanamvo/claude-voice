"""말하는 방식: '천천히 말해 줘', '좀 더 짧게 말해', '자세히 말해 줘' 를 기억 (PC 와 서버가 같이 씀).

data_dir/talk_style.json 에 {"pace": -2..+2, "length": "short"|"normal"|"long"} 만 저장합니다."""
from __future__ import annotations

import re

from config import load_json, save_json

FILE = "talk_style.json"
STEP = 10           # 한 번에 말 빠르기 10%씩
_LEN_NOTE = {"short": "\n\n사용자가 더 짧게 말해 달라고 했다: 대답은 한 문장, 길어도 두 문장으로 끝낸다.",
             "long": "\n\n사용자가 조금 자세히 말해 달라고 했다: 3~5문장으로 순서대로 설명한다 (여전히 말하듯이)."}


def load() -> dict:
    d = load_json(FILE, {}) or {}
    pace = d.get("pace", 0)
    return {"pace": max(-2, min(2, int(pace) if isinstance(pace, (int, float)) else 0)),
            "length": d.get("length") if d.get("length") in ("short", "normal", "long") else "normal"}


def parse(t: str) -> dict | None:
    """말에서 바꿀 것 찾기. 없으면 None."""
    t = (t or "").strip()
    tail = r"\s*(말해|말해\s*줘|말해\s*줄래|말해\s*주세요|얘기해\s*줘|얘기해|말씀해\s*주세요|읽어\s*줘|해\s*줘)?\s*(요)?"
    said = r"\s*(말해|말해\s*줘|말해\s*줄래|말해\s*주세요|얘기해\s*줘|얘기해|말씀해\s*주세요|읽어\s*줘)\s*(요)?"
    more = r"(좀\s*|조금\s*|더\s*|좀\s*더\s*|조금\s*더\s*)?"
    # '더 느리게', '더 빠르게' 만 있으면 영상 속도일 수 있어서, 말하라는 말이 붙을 때만 (천천히·또박또박은 그대로)
    if re.fullmatch(more + r"(천천히|또박또박)" + tail, t) or re.fullmatch(more + r"(느리게|느긋하게)" + said, t) or \
            re.fullmatch(r"(말|말이|말하는\s*거|목소리)\s*(가|이|좀|너무)?\s*(너무\s*)?(빨라|빠르다|빠른\s*것\s*같아)", t):
        return {"pace": "slower"}
    # '빨리 말해 봐'는 '어서 말해'일 수 있어서, '더/좀 빨리' 나 '빠르게' + 말하라는 말일 때만
    if re.fullmatch(r"((좀|조금|더|좀\s*더|조금\s*더)\s*(빨리|빠르게)|빠르게)" + said, t) or \
            re.fullmatch(r"(말|말이|말하는\s*거|목소리)\s*(가|이|좀|너무)?\s*(너무\s*)?(느려|느리다|답답해)", t):
        return {"pace": "faster"}
    if re.fullmatch(r"(말\s*)?(속도|빠르기)\s*(를|는)?\s*(원래대로|원래\s*속도로|보통으로|기본으로)\s*(해\s*줘|돌려\s*줘|해)?|원래\s*속도로\s*(말해\s*줘|말해)?", t):
        return {"pace": "normal"}
    if re.fullmatch(r"(좀\s*|조금\s*|더\s*|좀\s*더\s*|조금\s*더\s*|앞으로\s*|앞으로는\s*)?(짧게|간단히|간단하게|요점만|핵심만)" + tail, t) or \
            re.fullmatch(r"(말|대답)\s*(이|가|이\s*좀|좀)?\s*(너무\s*)?(길어|길다|장황해)", t):
        return {"length": "short"}
    if re.fullmatch(r"(앞으로\s*|앞으로는\s*)?(좀\s*|조금\s*|더\s*|좀\s*더\s*|조금\s*더\s*)?(자세히|자세하게|길게)\s*(말해|말해\s*줘|얘기해\s*줘|설명해\s*줘)\s*(요)?\s*앞으로", t) or \
            re.fullmatch(r"앞으로\s*(는\s*)?(좀\s*|조금\s*|더\s*|좀\s*더\s*)?(자세히|자세하게|길게)" + tail, t):
        return {"length": "long"}
    if re.fullmatch(r"(대답\s*)?(길이|말투|말하는\s*거)\s*(를|는)?\s*(원래대로|보통으로|기본으로)\s*(해\s*줘|돌려\s*줘|해)?", t):
        return {"length": "normal"}
    return None


def apply(p: dict) -> tuple[dict, str]:
    """바꾸고 (새 값, 할 말)."""
    d = load()
    if "pace" in p:
        old = d["pace"]
        d["pace"] = 0 if p["pace"] == "normal" else max(-2, min(2, old + (-1 if p["pace"] == "slower" else 1)))
        if p["pace"] == "normal":
            say = "원래 빠르기로 말할게요."
        elif d["pace"] == old:
            say = "지금이 가장 " + ("천천히예요." if p["pace"] == "slower" else "빠른 거예요.")
        else:
            say = "조금 더 천천히 말할게요." if p["pace"] == "slower" else "조금 더 빠르게 말할게요."
    else:
        d["length"] = p.get("length", "normal")
        say = {"short": "앞으로 짧게 말할게요.", "long": "앞으로 조금 자세히 말할게요.",
               "normal": "원래대로 말할게요."}[d["length"]]
    save_json(FILE, d)
    return d, say


def rate(base: str, pace: int | None = None) -> str:
    """'+12%' 같은 기본 빠르기에 pace 를 더함."""
    m = re.match(r"^\s*([+-]?\d+)", str(base or "+10"))
    v = int(m.group(1)) if m else 10
    v += STEP * (load()["pace"] if pace is None else pace)
    v = max(-30, min(60, v))
    return f"{v:+d}%"


def prompt_note() -> str:
    return _LEN_NOTE.get(load()["length"], "")
