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
            for cand in candidates:
                score = similarity(form, cand)
                # 영어 변형은 정확히 같을 때만
                if cand.isascii() and form != cand:
                    continue
                if score >= threshold and (best is None or score > best[1]):
                    used = 2 if (i + 1 < len(tokens) and form == tok + tokens[i + 1]) else 1
                    rest = " ".join(tokens[i + used:])
                    best = (rest, score, i)
    if best is None:
        return None
    rest, score, idx = best
    # 호출어가 문장 끝 쪽에 있고 앞에 긴 말이 있으면 ("...라고 클로드가 그랬어") 무시
    if idx > 2:
        return None
    return rest.strip(), score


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


def is_no(text: str) -> bool:
    n = normalize(text)
    return any(w in n for w in NO_WORDS)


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
    if not n or is_no(n):
        return False
    first = n.split(" ")[0]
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


def sound_key(text: str) -> str:
    """비교용: 정리 + 띄어쓰기 없앰 + 소리 나는 대로."""
    return liaison(normalize(text).replace(" ", ""))
