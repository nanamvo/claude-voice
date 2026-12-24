"""한국어 문장 다루기: 정리, 자모 단위 비슷한 말 찾기, 호출어 찾기."""
from __future__ import annotations

import re
import unicodedata

_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"

# 소리가 비슷해서 받아쓰기가 헷갈리는 자음을 하나로 묶음 (ㅋ/ㄱ/ㄲ 등)
_SIMILAR = {"ㄲ": "ㄱ", "ㅋ": "ㄱ", "ㄸ": "ㄷ", "ㅌ": "ㄷ", "ㅃ": "ㅂ", "ㅍ": "ㅂ",
            "ㅆ": "ㅅ", "ㅉ": "ㅈ", "ㅊ": "ㅈ", "ㅐ": "ㅔ", "ㅒ": "ㅖ", "ㅙ": "ㅞ", "ㅚ": "ㅞ"}


def normalize(text: str) -> str:
    """소문자, 문장부호 제거, 공백 하나로."""
    text = unicodedata.normalize("NFC", text or "").lower()
    text = re.sub(r"[^\w\s:%.]", " ", text)
    text = text.replace(".", " ")
    return re.sub(r"\s+", " ", text).strip()


def to_jamo(text: str, loose: bool = True) -> str:
    out = []
    for ch in text:
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            parts = [_CHO[code // 588], _JUNG[(code % 588) // 28]]
            jong = _JONG[code % 28]
            if jong != " ":
                parts.append(jong)
        else:
            parts = [ch]
        for p in parts:
            out.append(_SIMILAR.get(p, p) if loose else p)
    return "".join(out)


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(a: str, b: str) -> float:
    ja, jb = to_jamo(a.replace(" ", "")), to_jamo(b.replace(" ", ""))
    if not ja and not jb:
        return 1.0
    return 1.0 - levenshtein(ja, jb) / max(len(ja), len(jb))


# 받아쓰기가 "클로드"를 이렇게 적는 경우가 많음
WAKE_VARIANTS_EXTRA = ["클로드", "클라우드", "글로드", "크로드", "클로두", "클롯", "claude", "cloud", "clode"]

_JOSA = ("야", "아", "님", "씨", "가", "는", "한테", "에게", "이", "요", "도", "랑", "의")


# 다른 낱말과 헷갈리기 쉬운 변형 ('클라우드' 저장, 'cloud' 같은 말이 영상에서 자주 나옴) -> 확인할 땐 뺌
LOOSE_VARIANTS = ("클라우드", "cloud")

# '클로드'와 소리가 아주 비슷하지만 다른 낱말 (옆 사람 말에 섞여 나옴) -> 받아쓰기가 이렇게 적었으면 부른 게 아님
HARD_NEGATIVES = {"클로즈", "클로즈업", "클로저", "클로즈드", "클로젯", "클로징"}
# 이름 뒤에 붙는 덧말 ('볼륨 줄여 클로드 좀')
TRAIL_FILLERS = {"좀", "빨리", "얼른", "제발", "요", "부탁", "부탁해", "부탁해요", "응", "어", "지금", "당장"}


def find_wake(text: str, wake_words: list[str], threshold: float = 0.75, loose: bool = True):
    """문장 안에서 호출어를 찾습니다.

    찾으면 (호출어 뒤에 남은 말, 점수) 를, 못 찾으면 None 을 돌려줍니다.
    "야 클로드 유튜브 켜줘" -> ("유튜브 켜줘", 1.0)
    """
    norm = normalize(text)
    if not norm:
        return None
    tokens = norm.split(" ")
    candidates = list(dict.fromkeys([w.lower() for w in wake_words] + WAKE_VARIANTS_EXTRA))
    if not loose:
        candidates = [c for c in candidates if c not in LOOSE_VARIANTS]
    best = None
    for i, tok in enumerate(tokens):
        forms = {tok}
        for j in _JOSA:
            if tok.endswith(j) and len(tok) > len(j):
                forms.add(tok[: -len(j)])
        # 두 단어로 쪼개 적은 경우 ("클 로드")
        if i + 1 < len(tokens):
            forms.add(tok + tokens[i + 1])
        for form in forms:
            if form in HARD_NEGATIVES or tok in HARD_NEGATIVES:
                continue
            for cand in candidates:
                score = similarity(form, cand)
                # 영어 변형은 정확히 같을 때만
                if cand.isascii() and form != cand:
                    continue
                if score >= threshold and (best is None or score > best[1]):
                    used = 2 if (i + 1 < len(tokens) and form == tok + tokens[i + 1]) else 1
                    rest = " ".join(tokens[i + used:])
                    best = (rest, score, i)
    core = list(tokens)
    while len(core) > 1 and core[-1] in TRAIL_FILLERS:
        core.pop()          # '볼륨 줄여 클로드 좀' -> 끝의 '좀'은 떼고 봄
    tail = _wake_at_end(core, candidates, max(threshold, 0.85))
    rest_only = (best[0].split() if best else [])
    filler_rest = bool(rest_only) and all(t in TRAIL_FILLERS or t in candidates for t in rest_only)
    if tail is not None and (best is None or best[2] > 2 or not best[0].strip() or filler_rest):
        # "볼륨 줄여 클로드", "유튜브 꺼줘 클로드야": 끝에 이름을 붙여 부름 -> 앞말이 명령
        return tail
    if best is None:
        return None
    rest, score, idx = best
    if filler_rest:
        rest = ""           # '클로드 좀' -> 부르기만 한 것
    # 호출어가 문장 끝 쪽에 있고 앞에 긴 말이 있으면 ("...라고 클로드가 그랬어") 무시
    if idx > 2:
        return None
    return rest.strip(), score


# 이름 앞에 붙는 부르는 말 ('야 클로드', '저기 클로드') -> 명령이 아님
_CALL_WORDS = {"야", "어이", "저기", "저기요", "헤이", "hey", "아", "오케이", "있잖아", "이봐", "음", "어"}
_VOCATIVE = ("", "야", "아", "님", "씨")


def _wake_at_end(tokens: list[str], candidates: list[str], threshold: float):
    """마지막 낱말이 부르는 이름이면 (앞말, 점수). '클로드가'처럼 이야기하는 토씨면 None."""
    if len(tokens) < 2:
        return None
    tok = tokens[-1]
    if tok in HARD_NEGATIVES:
        return None
    best = None
    for suf in _VOCATIVE:
        if suf and not (tok.endswith(suf) and len(tok) > len(suf)):
            continue
        form = tok[: len(tok) - len(suf)] if suf else tok
        for cand in candidates:
            if cand in LOOSE_VARIANTS or (cand.isascii() and form != cand):
                continue
            sc = similarity(form, cand)
            if sc >= threshold and (best is None or sc > best):
                best = sc
    if best is None:
        return None
    before = [t for t in tokens[:-1] if t not in _CALL_WORDS]
    if not before:
        return None
    return " ".join(before), best


def has_end_phrase(text: str, end_phrases: list[str]) -> bool:
    norm = normalize(text).replace(" ", "")
    if not norm:
        return False
    for p in end_phrases:
        pn = normalize(p).replace(" ", "")
        if not pn:
            continue
        if len(pn) <= 2:
            # "끝", "그만" 같은 짧은 말은 문장 전체가 그 말일 때만
            if norm in (pn, pn + "요", pn + "이야", pn + "해", pn + "해요", pn + "내"):
                return True
        elif pn in norm:
            return True
    return False


YES_FIRST = {"응", "어", "엉", "웅", "네", "넵", "넹", "예", "그래", "그럼", "좋아", "맞아", "ㅇㅇ", "오케이", "ok", "yes", "당연하지", "당연히"}
YES_PHRASES = ("해줘", "해 줘", "꺼줘", "꺼 줘", "진행해", "부탁해", "만들어줘", "저장해")
NO_WORDS = ("아니", "아냐", "아뇨", "취소", "하지마", "하지 마", "놔둬", "놔 둬", "그만", "싫어", "안 해", "안해", "no")


# '잠깐만', '이따가', '아직' — 지금은 하지 말고 기다려 달라는 말 (네·아니요가 아님)
_HOLD = re.compile(r"(잠깐|잠시|기다려|기다리|이따|있다가|나중에|아직|좀\s*있다)")
# '보내지 마', '안 돼', '됐어', '필요 없어' — 앞에 '응'·'어'가 붙어도 하지 말라는 말
_NEG = re.compile(r"(지\s*마|지\s*말|면\s*안\s*돼|지\s*않|안\s*돼|안\s*할|안\s*보내|됐어|됐다|됐고|됐습니다|"
                  r"필요\s*없|말아|말자|싫|취소|그만|하지\s*마|놔둬|스톱|멈춰)")


def is_no(text: str) -> bool:
    n = normalize(text)
    return any(w in n for w in NO_WORDS) or bool(_NEG.search(n))


def is_hold(text: str) -> bool:
    """'어 잠깐만', '응 근데 잠깐', '이따가', '아직' — 네도 아니요도 아닌 '기다려'. (하지 말라는 말이 같이 있으면 아님)"""
    n = normalize(text)
    return bool(n) and bool(_HOLD.search(n)) and not is_no(n)


# ---------------------------------------------------------------- 대답 흐름 (앞에서 '응' 하고 뒤에서 뒤집기)
_AF_YES = re.compile(r"(응+|으응|어+|엉|웅|네+|예|넵|넹|그래|그래요|맞아|맞아요|맞지|맞죠|좋아|좋아요|오케이|ok|ㅇㅇ|"
                     r"보내|보내줘|보내요|보내줘요|보내주세요|보내라|해줘|해|해요|해주세요|부탁해|진행해|그걸로)")
_AF_NO = re.compile(r"(아니|아니야|아니요|아니다|아니라|아니고|아니지|아냐|아뇨|노|no|말고|말구|됐어|됐어요|됐다|됐고|"
                    r"그만|그만해|취소|취소해|싫어|싫어요|하지마|안돼|안해)")
_AF_HOLD = re.compile(r"(잠깐|잠깐만|잠깐만요|잠시|잠시만|잠시만요|이따|이따가|기다려|기다려봐|나중에|아직)")
_AF_SKIP = {"줘", "줘요", "주세요", "아", "음", "엄", "그", "그거", "그게", "그냥", "근데", "좀", "요", "아이", "에이", "야", "저기", "일단"}


def answer_flow(text: str) -> tuple[list[str], list[str]]:
    """대답 속 '네·아니·잠깐'을 말한 차례대로 ('응 그거 보내줘 아 아니다' -> ['yes','yes','no']).
    돌려주는 값: (차례, 마지막 표시 뒤에 남은 다른 말)."""
    toks = normalize(text or "").replace(",", " ").split()
    seq: list[str] = []
    tail: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i].strip(".!?~…")
        nxt = toks[i + 1].strip(".!?~…") if i + 1 < len(toks) else ""
        # '보내지 마', '보내지 말고', '하지 마' — 두 낱말에 걸친 '하지 말라'
        if t.endswith("지") and len(t) >= 2 and re.match(r"^(마|말|않)", nxt):
            seq.append("no"); tail = []; i += 2
            continue
        if re.search(r"지(마|말|말고|마요|마세요|않아)$", t) and len(t) >= 3:
            seq.append("no"); tail = []
        elif t == "안" and re.match(r"^(돼|해|보내|할)", nxt):
            seq.append("no"); tail = []; i += 2
            continue
        elif _AF_NO.fullmatch(t):
            seq.append("no"); tail = []
        elif _AF_HOLD.fullmatch(t):
            seq.append("hold"); tail = []
        elif _AF_YES.fullmatch(t):
            seq.append("yes"); tail = []
        elif t not in _AF_SKIP:
            tail.append(t)
        i += 1
    return seq, tail


def mixed_answer(text: str) -> bool:
    """'응 보내 아니야', '어어 그거 말고', '보내 말고 지워' — 네와 아니·잠깐이 섞인 대답."""
    seq, _ = answer_flow(text)
    return "yes" in seq and ("no" in seq or "hold" in seq)


def flipped_to_yes(text: str) -> bool:
    """'아니 보내 줘', '아니야 보내', '보내지 마 아니 보내'처럼 아니라고 했다가 마지막에 하라고 한 말.
    마지막 뜻이 '하라'여도 섞였으니 바로 하지 않고 한 번 더 물을 때 씀."""
    seq, tail = answer_flow(text)
    return mixed_answer(text) and seq[-1] == "yes" and not tail


def wants_send(text: str) -> bool:
    """'보내', '보내 줘', '응 보내' — '보내지 마', '아직 보내지 말고', '잠깐만 보내지 마'는 아님."""
    n = normalize(text)
    return "보내" in n and not is_no(n) and not is_hold(n) and not mixed_answer(n)


_NO_LEAD = re.compile(r"^(아니\s*그게\s*아니라|그게\s*아니라|아니라|아니고|아니야|아니요|아니|아냐|아뇨|노|no)\s*[,.!~ ]*\s*")


def correction_rest(text: str) -> str:
    """'아니, 크롬은 닫고 유튜브 앱에서 틀어' 처럼 '아니' 뒤에 고쳐 말한 명령이 붙어 있으면 그 부분. 없으면 ''."""
    t = (text or "").strip()
    m = _NO_LEAD.match(t)
    if not m:
        return ""
    rest = t[m.end():].strip(" ,.!?~")
    return rest if len(normalize(rest).split()) >= 2 else ""


def is_yes(text: str) -> bool:
    n = normalize(text)
    if not n or is_no(n) or is_hold(n) or mixed_answer(n):
        return False                     # '어 잠깐만', '응 보내지 마', '어 됐어', '어어 그거 말고'는 '네'가 아님
    first = n.split(" ")[0]
    first = re.sub(r"^(네|응|어|예|넵|엉|웅)\1+$", r"\1", first)     # '네네', '응응' — 웅얼거린 '네'
    for suffix in ("요", "용"):
        if first.endswith(suffix) and first[:-1] in YES_FIRST:
            first = first[:-1]
    return first in YES_FIRST or any(p in n for p in YES_PHRASES)


# ---------------------------------------------------------------- AI 내부 표시 떼기
# AI 가 대답 앞에 붙이는 @none/@end/@ignore/@learn 표시. 앞뒤에 따옴표·별표·괄호가 붙거나
# 문장 중간에 들어가도 절대 소리 내 읽지 않게 합니다 ("골뱅이 이그노어" 방지).
AI_TAGS = ("none", "end", "ignore", "propose_learn", "learn", "computer", "search")
_TAG_CORE = r"[@＠]\s*(?:action\s*[:=]\s*)?(" + "|".join(AI_TAGS) + r")(?![a-z])"
_WRAP = r"[\s*_`\"'“”‘’「」『』()\[\]{}<>#~:.\-]*"
AI_TAG_ANY = re.compile(r"[*_`\"'“”‘’「『(\[]*" + _TAG_CORE + r"[*_`\"'”’」』)\]]*", re.I)
AI_TAG_LEAD = re.compile(r"^" + _WRAP + _TAG_CORE + _WRAP, re.I)
_LEAD_JUNK = re.compile(r"^" + _WRAP)


def find_ai_tags(text: str) -> list[str]:
    return [m.group(1).lower() for m in AI_TAG_ANY.finditer(text or "")]


def strip_ai_tags(text: str) -> str:
    """'@ignore', '**@none**', '"@end" 안녕히' -> 표시를 뺀 글. 남는 게 없으면 ''."""
    t = AI_TAG_ANY.sub(" ", text or "")
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    # 표시만 있고 남은 게 꾸밈 글자뿐이면 말할 게 없음
    if not re.search(r"[0-9A-Za-z가-힣ㄱ-ㅎㅏ-ㅣ]", t):
        return ""
    return t


def lead_junk_len(text: str) -> int:
    m = _LEAD_JUNK.match(text or "")
    return m.end() if m else 0


# ---- 소리 나는 대로 (받아쓰기는 '부거 나옴'을 '북어나옴'처럼 같은 소리의 다른 글자로 적기도 함)
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JONG = ["", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ",
         "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ"]
# 받침이 다음 글자 'ㅇ' 자리로 넘어갈 때: (남는 받침, 넘어가는 소리)
_MOVE = {"ㄱ": ("", "ㄱ"), "ㄲ": ("", "ㄲ"), "ㄳ": ("ㄱ", "ㅆ"), "ㄴ": ("", "ㄴ"), "ㄵ": ("ㄴ", "ㅈ"), "ㄷ": ("", "ㄷ"),
         "ㄹ": ("", "ㄹ"), "ㄺ": ("ㄹ", "ㄱ"), "ㄻ": ("ㄹ", "ㅁ"), "ㄼ": ("ㄹ", "ㅂ"), "ㄽ": ("ㄹ", "ㅆ"), "ㄾ": ("ㄹ", "ㅌ"),
         "ㄿ": ("ㄹ", "ㅍ"), "ㅁ": ("", "ㅁ"), "ㅂ": ("", "ㅂ"), "ㅄ": ("ㅂ", "ㅆ"), "ㅅ": ("", "ㅅ"), "ㅆ": ("", "ㅆ"),
         "ㅈ": ("", "ㅈ"), "ㅊ": ("", "ㅊ"), "ㅋ": ("", "ㅋ"), "ㅌ": ("", "ㅌ"), "ㅍ": ("", "ㅍ")}


def _syl(c: str):
    o = ord(c) - 0xAC00
    return (o // 588, (o % 588) // 28, o % 28) if 0 <= o < 11172 else None


def _mk(cho: int, jung: int, jong: int) -> str:
    return chr(0xAC00 + cho * 588 + jung * 28 + jong)


def liaison(text: str) -> str:
    """받침 뒤에 'ㅇ'으로 시작하는 글자가 오면 받침을 넘겨 소리 나는 대로 ('북어' -> '부거', '닭이' -> '달기').
    띄어쓰기를 넘어서도 넘김 (받아쓰기 띄어쓰기는 믿을 수 없어서)."""
    chars = [c for c in (text or "") if not c.isspace()]
    out = list(chars)
    for i in range(len(out) - 1):
        a, b = _syl(out[i]), _syl(out[i + 1])
        if not a or not b or b[0] != _CHO.index("ㅇ"):
            continue
        jong = _JONG[a[2]]
        if jong not in _MOVE:
            continue
        keep, moved = _MOVE[jong]
        out[i] = _mk(a[0], a[1], _JONG.index(keep))
        out[i + 1] = _mk(_CHO.index(moved), b[1], b[2])
    return "".join(out)


# 표준 발음법 몇 가지를 글자 단위로 (받아쓰기가 '국물'을 '궁물', '좋다'를 '조타'로 적어도 같은 말로 보려고)
# 규칙은 국립국어원 표준 발음법(제9·12·18·19·20항)을 보고 직접 짠 것 (외부 코드 없음)
_NEUT = {"ㄲ": "ㄱ", "ㅋ": "ㄱ", "ㄳ": "ㄱ", "ㄺ": "ㄱ", "ㅅ": "ㄷ", "ㅆ": "ㄷ", "ㅈ": "ㄷ", "ㅊ": "ㄷ", "ㅌ": "ㄷ",
         "ㅎ": "ㄷ", "ㅍ": "ㅂ", "ㄿ": "ㅂ", "ㅄ": "ㅂ", "ㄵ": "ㄴ", "ㄶ": "ㄴ", "ㄻ": "ㅁ", "ㄼ": "ㄹ", "ㄽ": "ㄹ",
         "ㄾ": "ㄹ", "ㅀ": "ㄹ"}
_ASP = {"ㄱ": "ㅋ", "ㄷ": "ㅌ", "ㅈ": "ㅊ", "ㅂ": "ㅍ"}
_NASAL = {"ㄱ": "ㅇ", "ㄷ": "ㄴ", "ㅂ": "ㅁ"}
_TENSE = {"ㄲ": "ㄱ", "ㄸ": "ㄷ", "ㅃ": "ㅂ", "ㅆ": "ㅅ", "ㅉ": "ㅈ"}
_JUNG_MERGE = {1: 5, 3: 7, 10: 11, 15: 11}   # ㅐ->ㅔ, ㅒ->ㅖ, ㅙ->ㅞ, ㅚ->ㅞ (요즘 말에서 거의 같은 소리)


def pronounce(text: str) -> str:
    """소리 나는 대로 (비교용, 정확한 발음 사전은 아님): 연음, ㅎ 탈락·거센소리, 받침 대표음, 콧소리되기, 흐름소리되기."""
    out = list(liaison_h(text))
    n = len(out)
    for i in range(n - 1):
        a, b = _syl(out[i]), _syl(out[i + 1])
        if not a or not b:
            continue
        jong, cho = _JONG[a[2]], _CHO[b[0]]
        # ㅎ 받침 + ㄱㄷㅈ -> ㅋㅌㅊ (좋다 -> 조타), ㄱㄷㅂㅈ 받침 + ㅎ -> 거센소리 (축하 -> 추카)
        if jong in ("ㅎ", "ㄶ", "ㅀ") and cho in _ASP:
            keep = {"ㅎ": "", "ㄶ": "ㄴ", "ㅀ": "ㄹ"}[jong]
            out[i] = _mk(a[0], a[1], _JONG.index(keep))
            out[i + 1] = _mk(_CHO.index(_ASP[cho]), b[1], b[2])
            continue
        nj = _NEUT.get(jong, jong)
        if cho == "ㅎ" and nj in _ASP:
            out[i] = _mk(a[0], a[1], 0)
            out[i + 1] = _mk(_CHO.index(_ASP[nj]), b[1], b[2])
            continue
        if nj != jong:
            out[i] = _mk(a[0], a[1], _JONG.index(nj))
            a = _syl(out[i])
            jong = nj
        # 흐름소리되기: ㄴ+ㄹ, ㄹ+ㄴ -> ㄹㄹ (신라 -> 실라)
        if (jong == "ㄴ" and cho == "ㄹ") or (jong == "ㄹ" and cho == "ㄴ"):
            out[i] = _mk(a[0], a[1], _JONG.index("ㄹ"))
            out[i + 1] = _mk(_CHO.index("ㄹ"), b[1], b[2])
            continue
        # ㅁ·ㅇ + ㄹ -> ㄴ (침략 -> 침냑), ㄱ·ㅂ + ㄹ -> ㅇ·ㅁ + ㄴ (협력 -> 혐녁)
        if cho == "ㄹ" and jong in ("ㅁ", "ㅇ", "ㄱ", "ㅂ"):
            out[i + 1] = _mk(_CHO.index("ㄴ"), b[1], b[2])
            cho = "ㄴ"
        # 콧소리되기: ㄱㄷㅂ 받침 + ㄴㅁ -> ㅇㄴㅁ (국물 -> 궁물, 합니다 -> 함니다)
        if cho in ("ㄴ", "ㅁ") and jong in _NASAL:
            out[i] = _mk(a[0], a[1], _JONG.index(_NASAL[jong]))
    if out:
        last = _syl(out[-1])
        if last and _JONG[last[2]] in _NEUT:
            out[-1] = _mk(last[0], last[1], _JONG.index(_NEUT[_JONG[last[2]]]))
    return "".join(out)


def liaison_h(text: str) -> str:
    """연음 + 'ㅎ' 받침이 모음 앞에서 빠지는 것 ('좋아' -> '조아', '않아' -> '아나', '싫어' -> '시러')."""
    chars = [c for c in (text or "") if not c.isspace()]
    for i in range(len(chars) - 1):
        a, b = _syl(chars[i]), _syl(chars[i + 1])
        if not a or not b or b[0] != _CHO.index("ㅇ"):
            continue
        jong = _JONG[a[2]]
        if jong in ("ㅎ", "ㄶ", "ㅀ"):
            moved = {"ㅎ": "", "ㄶ": "ㄴ", "ㅀ": "ㄹ"}[jong]
            chars[i] = _mk(a[0], a[1], 0)
            if moved:
                chars[i + 1] = _mk(_CHO.index(moved), b[1], b[2])
    return liaison("".join(chars))


def loose(text: str) -> str:
    """더 느슨하게: 된소리 -> 예사소리, ㅐ/ㅔ 같은 소리로 (받아쓰기가 '꼭/곡', '게임/개임'을 헷갈림)."""
    out = []
    for c in text:
        s = _syl(c)
        if not s:
            out.append(c)
            continue
        cho = _CHO.index(_TENSE.get(_CHO[s[0]], _CHO[s[0]]))
        out.append(_mk(cho, _JUNG_MERGE.get(s[1], s[1]), s[2]))
    return "".join(out)


def sound_key(text: str) -> str:
    """비교용: 정리 + 띄어쓰기 없앰 + 소리 나는 대로 + 헷갈리는 소리 합치기."""
    return loose(pronounce(normalize(text).replace(" ", "")))
