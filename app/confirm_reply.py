"""되묻기("○○ 맞아요?", "○○ 말씀이세요?")에 돌아온 대답 가르기.

빠르게·웅얼거리며 한 "응", "어어", "네에", "아니 ○○", "그거 말고 ○○"를 알아듣고,
대답 대신 다른 명령("어 볼륨 줄여")을 바로 말하면 기다리던 질문이 그 명령을 먹지 않게 함.
돌려주는 값: ("yes", 남은말) / ("no", "") / ("fix", 고친 이름) / ("cancel", "") /
("new", 새 명령) / ("", "") = 대답이 아님(기다림을 풀고 보통 말로 처리).
"""
from __future__ import annotations

import re

from text_utils import answer_flow, normalize

YES = {"응", "어", "엉", "웅", "음응", "네", "넵", "넹", "예", "옙", "그래", "그럼", "좋아", "맞아", "맞어",
       "맞아요", "맞죠", "맞지", "맞습니다", "ㅇㅇ", "오케이", "ok", "okay", "yes", "그거", "그거야", "그거요",
       "그거지", "그치", "그렇지", "그렇죠", "당연하지", "당연히", "콜", "고고"}
# 'yes' 뒤에 붙어도 대답인 말 (새 명령이 아님)
YES_TAIL = YES | {"그걸로", "그거로", "해", "해줘", "해줘요", "해주세요", "줘", "틀어", "틀어줘", "열어", "열어줘",
                  "켜줘", "찾아줘", "검색해줘", "실행해줘", "부탁해", "부탁해요", "좀", "빨리", "얼른", "요", "고마워",
                  "그대로", "가자", "가", "진행해", "응응", "어어", "네네", "맞아맞아", "그래그래", "거",
                  "그", "그거로", "마자", "마저"}
NO = {"아니", "아니야", "아니요", "아뇨", "아냐", "아닌데", "아니거든", "노", "no", "놉", "틀렸어", "틀려",
      "그거아니야", "그거아니고", "아니라고"}
HESITATE = {"음", "으음", "흠", "엄", "아", "에", "저기", "그"}
CANCEL = re.compile(r"^(됐어|됐다|됐어요|괜찮아|괜찮아요|취소|취소해|그만|그만해|하지\s*마|안\s*해|놔둬|아니\s*됐어|아니야\s*됐어)$")
_FIX_LEAD = re.compile(
    r"^(?:(?:아니\s*그게\s*아니라|그게\s*아니라|아니라|아니고|아니야|아니요|아니|아냐|아뇨|노)\s*[,.!~ ]*)?"
    r"(?:(?:그거|그게|그건|그거는|이거|저거)\s*(?:말고|아니고|아니라)|말고)?\s*[,.!~ ]*")
_FIX_TAIL = re.compile(r"\s*(?:이?라고요?|이?라니까|이?요|이?야|이에요|예요|요|말이야|말이에요)$")
_NO_ONLY = re.compile(r"^(아니|아니야|아니요|아뇨|아냐|아닌데|노|no|놉)+$")


_LEADS = {"아", "어", "응", "음", "엄", "에", "에이", "야", "아니", "아냐", "아니야", "아뇨", "네", "그래", "근데", "아이",
          "그냥", "일단", "이제", "아직", "좀", "제발"}
_HOLD_RE = re.compile(r"^(잠깐|잠깐만|잠깐만요|잠시만|잠시만요|잠시|기다려|기다려\s*봐|기다려\s*줘|기다려\s*주세요|"
                      r"이따|이따가|이따가요|나중에|있다가|좀\s*있다가|아직|아직요)(\s*(봐|줘|요|기다려|있어\s*봐))?$")
_CANCEL_RE = re.compile(r"^(됐어|됐다|됐어요|됐고|됐습니다|그만|그만해|그만해요|취소|취소해|하지\s*마|하지\s*마요|안\s*해|안\s*할래|"
                        r"필요\s*없어|필요\s*없어요|놔둬|놔둬요|쉿|조용히\s*해|스톱|멈춰|안\s*돼)$")


def interjection(text: str) -> str:
    """'어 잠깐만', '응 잠깐', '아니 잠깐만' -> 'hold' / '아냐 됐어', '어 됐어', '그만 그만', '아 됐다' -> 'cancel'.
    앞에 붙은 '어·응·아니·아냐'와 되풀이('됐어 됐어')를 걷어 내고 남은 게 멈춤·취소 말뿐일 때만. 아니면 ''."""
    n = normalize(text or "").strip(" .,!?~…")
    toks = [_squash(t) for t in n.split()]
    toks = [t for t in toks if t]
    had_lead = False
    while len(toks) > 1 and toks[0] in _LEADS:
        toks, had_lead = toks[1:], True
    # 되풀이 ('그만 그만', '됐어 됐어', '잠깐 잠깐만')
    while len(toks) > 1 and (toks[0] == toks[1] or toks[1].startswith(toks[0])):
        toks = toks[1:]
    rest = " ".join(toks)
    if not rest:
        return ""
    if _CANCEL_RE.match(rest) or _CANCEL_RE.match(rest.replace(" ", "")):
        return "cancel"
    if _HOLD_RE.match(rest) or _HOLD_RE.match(rest.replace(" ", "")):
        return "hold"
    if had_lead and rest in ("아직", "아직요"):
        return "hold"
    return ""


def _squash(tok: str) -> str:
    """'네에'→'네', '으응'→'응', '어어'→'어', '응응응'→'응' (웅얼거림·늘인 말)."""
    t = tok.strip(" .,!?~…")
    t = re.sub(r"^으(?=응)", "", t)
    t = re.sub(r"(.)\1+$", r"\1", t)          # 같은 글자 반복
    t = re.sub(r"^(네|예|응|어|엉|웅)(에|애|어|으|응)$", r"\1", t)
    for suf in ("요", "용"):
        if t.endswith(suf) and t[:-1] in YES:
            t = t[:-1]
    return t


def classify(text: str, command_of=None) -> tuple[str, str]:
    """command_of(말) -> 할 일 종류('chat'이면 할 일 없음). 새 명령 가르는 데 씀."""
    raw = (text or "").strip()
    n = normalize(raw).strip(" .,!?~…")
    if not n:
        return "", ""
    flat = n.replace(" ", "")
    if CANCEL.match(n) or CANCEL.match(flat):
        return "cancel", ""
    # 짧은 끼어들기: '어 잠깐만', '응 근데 잠깐' -> 기다림 / '아냐 됐어', '어 됐어', '그만 그만' -> 취소
    sq = interjection(n)
    if sq:
        return sq, ""
    # '응 맞아 아 아니다', '어 아니다', '응 보내 아니야' — 앞에서 '응' 하고 뒤에서 뒤집음: 마지막 뜻을 따름.
    # '아니 맞아'처럼 아니라고 했다가 '맞아'로 끝나면 섞여서 모르니 다시 물음 ('unsure').
    seq, tail = answer_flow(n)
    if "yes" in seq and ("no" in seq or "hold" in seq) and not tail:
        return {"no": "no", "hold": "hold", "yes": "unsure"}[seq[-1]], ""
    if "yes" in seq and seq[-1] == "no" and tail:
        return classify("아니 " + " ".join(tail), command_of)   # '응 그거 말고 윤가놈' = '아니 윤가놈'
    toks = [_squash(t) for t in n.split()]
    toks = [t for t in toks if t]
    # 앞 머뭇거림 ('음 맞아', '아 아니 윤가놈', '흠 그래')
    while len(toks) > 1 and toks[0] in HESITATE:
        toks = toks[1:]
        n = " ".join(toks)
        flat = n.replace(" ", "")
    if not toks:
        return "", ""
    # --- 아니 / 그거 말고
    if toks[0] in NO or _NO_ONLY.match(toks[0]) or re.match(r"^(그거|그게|그건|이거|저거)?\s*(말고|아니고|아니라)\b", n) \
            or flat.startswith(("그거말고", "그게말고", "그건말고", "그거아니고", "그게아니라")):
        rest = _FIX_LEAD.sub("", n, count=1).strip(" ,.!?~")
        rest = _FIX_TAIL.sub("", rest).strip(" ,.!?~")
        if not rest or _NO_ONLY.match(rest.replace(" ", "")):
            return "no", ""
        kind = command_of(rest) if command_of else "chat"
        if kind and kind != "chat":
            return "new", rest
        if len(rest.replace(" ", "")) <= 20 and len(rest.split()) <= 3:
            return "fix", rest
        return "new", rest
    # --- 응 / 맞아 (+ 붙은 말)
    if toks[0] in YES or flat in YES:
        i = 0
        while i < len(toks) and toks[i] in YES_TAIL:
            i += 1
        rest = " ".join(toks[i:])
        if not rest:
            return "yes", ""
        kind = command_of(rest) if command_of else "chat"
        if kind and kind != "chat":
            return "new", rest           # '어 볼륨 줄여' — 대답 대신 새 명령
        if len(rest.replace(" ", "")) <= 4:
            return "yes", rest           # '응 맞아용' 같은 짧은 꼬리
        return "new", rest               # '어 근데 오늘 날씨 어때'
    return "", ""
