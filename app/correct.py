"""받아쓴 말 바로잡기 (문맥 보정).

1) 자주 틀리는 말은 표로 바로 고침 ('1시정지' -> '일시정지', '유투브' -> '유튜브').
2) 명령 낱말·설치된 앱/게임 이름과 소리(자모)가 아주 비슷한 낱말은 그 이름으로 맞춤.
3) 그래도 애매하면(이름과 '꽤' 비슷한데 확실하지 않을 때만) 빠른 AI 에게 2초 남짓 안에 고쳐 달라고 함.
   AI 가 늦거나 없으면 원래 말 그대로 씀. 음성은 보내지 않고 글자만 보냄.
"""
from __future__ import annotations

import logging
import re

from text_utils import similarity

log = logging.getLogger("correct")

# (틀리게 적히는 모양, 바른 말)
RULES: list[tuple[str, str]] = [
    (r"(?:1|일)\s?시\s?(?:정지|전지|정치)", "일시정지"),
    (r"(?:1|일)\s?시\s?(?:중지|중치)", "일시중지"),
    (r"유투브|유트브|유튜부|유뷰브|유튭|유 튜브", "유튜브"),
    (r"(?:2|이)\s?전\s?(?:곡|꼭)", "이전 곡"),
    (r"다음\s?꼭", "다음 곡"),
    (r"음소\s거", "음소거"),
    (r"캡쳐", "캡처"),
    (r"카톡\s?으로|카 톡", "카톡"),
    (r"맑기를?\s?못", "말귀를 못"),
    (r"(?:재|제)\s?생\s?해", "재생해"),
    (r"(?:볼륨|볼룸|불륨)", "볼륨"),
    # 받아쓰기가 자주 '꺼져/켜져'로 적는 부탁 ('유튜브 꺼줘' -> '유튜브 꺼져')
    (r"(꺼|켜|틀어|열어|닫아)\s?져\s*(?:요)?[.!?]?$", r"\1줘"),
    (r"멈쳐", "멈춰"),
    (r"(\d|두|한|일|이)\s?(?:배석|배쏙|배 속)", r"\1배속"),
    (r"넷\s?플렉스|넷 플릭스", "넷플릭스"),
    (r"까까오\s?톡|카카오 톡", "카카오톡"),
    (r"메모\s?짱|메모 장", "메모장"),
    (r"블루 투스|불루\s?투스", "블루투스"),
    (r"와이 파이|와 이파이", "와이파이"),
    (r"닥\s?모드", "다크 모드"),
    (r"새로\s?고칠", "새로고침"),
    (r"그롬|크롱|크럼", "크롬"),
    # 말끝이 뭉개져 적히는 부탁 ('켜조', '꺼조', '넘겨조', '해조' -> '…줘', '꺼저' -> '꺼줘')
    (r"(꺼|켜|틀어|열어|닫아|넘겨|깨워|멈춰|줄여|올려|찾아|보여|알려|읽어|해)\s?조(?![가-힣])", r"\1줘"),
    (r"(꺼|켜|틀어|열어|닫아|넘겨|깨워|멈춰|줄여|올려|찾아|보여|알려|읽어|해)\s?저\s*(요)?[.!?]?$", r"\1줘"),
    (r"(?<![가-힣])보네\s?(줘|줘요|줄래|조)", r"보내 \1"),
    (r"(볼륨|소리|음량)\s?(을|를)?\s?주려", r"\1 줄여"),
    (r"멈처", "멈춰"),
    (r"(?<![가-힣])어떼(?![가-힣])", "어때"),
    (r"(?<![가-힣])다다\s?(줘|조|줄래)", r"닫아\1"),
    (r"(알람|알림|타이머)\s?(을|를)?\s?마쳐", r"\1 맞춰"),
]

# 명령에 쓰이는 낱말 (한 낱말이 이것들과 소리가 아주 비슷하면 맞춤)
COMMAND_WORDS = ["일시정지", "일시중지", "다시재생", "다음곡", "이전곡", "음소거", "유튜브", "검색해", "캡처",
                 "저장해", "절전", "재시작", "잠금", "타이머", "알람", "닫아줘", "사진", "이미지", "카카오톡",
                 "메일", "크롬", "네이버", "구글", "꺼줘", "켜줘", "열어줘", "틀어줘", "멈춰", "볼륨",
                 "되돌려줘", "바탕화면", "휴지통", "다운로드", "전체화면", "최소화", "최대화", "블루투스", "와이파이",
                 "날씨", "환율", "비트코인", "배속", "자막", "새로고침", "모니터", "넷플릭스", "메모장", "엣지",
                 "복사해", "붙여넣어", "되돌려"]

# 받아쓰기가 자주 틀리는 명령 낱말 (Deepgram 힌트로 보냄. 흔한 말은 넣지 않음)
TRICKY_WORDS = ["일시정지", "다시 재생", "음소거", "배속", "새로고침", "전체화면", "바탕화면", "최소화", "되돌려줘"]

# 소리가 비슷해 자주 헷갈리는 짝 (바로 바꾸지 않고, AI 교정에 '이럴 수 있다'는 힌트로만 줌.
# 예: '부거'는 제목에 실제로 쓰인 말일 수 있어서 함부로 고치면 안 됨)
CONFUSABLE: list[tuple[str, str]] = [
    ("부거", "버거"), ("북어", "부거"), ("일시정지", "1시 정지"), ("말귀", "맑기"), ("클로드", "클라우드"),
    ("재생", "제생"), ("배속", "배석"), ("자막", "잡막"), ("다음 곡", "다음 꼭"), ("꺼줘", "꺼져"),
    ("켜줘", "켜져"), ("볼륨", "불륨"), ("롤", "놀"), ("배그", "베그"), ("디코", "티코"),
    ("마듀", "마두"), ("유희왕", "유이왕"), ("카톡", "가톡"), ("캡처", "갭처"), ("스샷", "스삿"),
]

_TAIL = re.compile(r"(을|를|이|가|은|는|좀|도|으로|로|에서|해줘|해|줘)$")


def rule_fix(text: str) -> str:
    out = text
    for pat, good in RULES:
        out = re.sub(pat, good, out)
    return out


def _snap_word(tok: str, words: list[str], need: float) -> str:
    if len(tok) < 3 or tok in words or re.search(r"\d", tok) or any(w in tok for w in words if len(w) >= 2):
        return tok      # 숫자가 든 말('2배속')이나 이미 명령 낱말을 품은 말은 건드리지 않음
    best, score = tok, need
    for w in words:
        if abs(len(w) - len(tok)) > 1:
            continue
        s = similarity(tok, w)
        if s >= score and s < 1.0:
            best, score = w, s
    return best


def local_fix(text: str, names: list[str] | None = None) -> str:
    """빠른 고침 (1ms 안팎). 원래 말과 같으면 그대로 돌려줌."""
    t = rule_fix(text)
    toks = t.split()
    names = [n for n in (names or []) if len(n.replace(" ", "")) >= 3]
    # 설치된 이름: 같은 낱말 수의 구간을 통째로 비교
    for n in sorted(names, key=lambda x: -len(x)):
        k = len(n.split())
        for i in range(0, max(0, len(toks) - k + 1)):
            win = toks[i:i + k]
            last = _TAIL.sub("", win[-1]) or win[-1]
            tail = win[-1][len(last):]
            joined = "".join(win[:-1] + [last])
            if joined == n.replace(" ", "") or len(joined) < 3:
                continue
            if similarity(joined, n) >= (0.84 if len(joined) >= 5 else 0.9):
                toks[i:i + k] = (n + tail).split()
                break
    toks = [_snap_word(x, COMMAND_WORDS, 0.8) for x in toks]
    return " ".join(toks)


def near_miss(text: str, names: list[str]) -> bool:
    """이름과 '꽤' 비슷한 구간이 있지만 확실하지 않을 때 (AI 고침이 쓸모 있을 때)."""
    toks = text.split()
    flat = text.replace(" ", "")
    for n in names:
        n2 = n.replace(" ", "")
        if len(n2) < 3 or n2 in flat:
            continue
        k = len(n.split())
        for size in {k, k + 1, max(1, k - 1)}:
            for i in range(0, max(0, len(toks) - size + 1)):
                w = "".join(toks[i:i + size])
                w = _TAIL.sub("", w) or w
                if 0.55 <= similarity(w, n2) < 0.84:
                    return True
    return bool(re.search(r"\d[가-힣]|[가-힣]\d", text))


AI_SYSTEM = ("너는 음성 받아쓰기 교정기다. 한국어 음성 비서에게 한 말이 받아쓰기에서 잘못 적혔을 수 있다. "
             "아래 이름·명령 목록을 참고해서 소리가 비슷하게 잘못 적힌 낱말만 바로잡아라. "
             "뜻을 바꾸거나 말을 보태지 말고, 고칠 게 없으면 그대로 돌려줘라. 교정된 문장 한 줄만 출력한다.")


def ai_prompt(text: str, names: list[str]) -> str:
    vocab = ", ".join(dict.fromkeys(names + COMMAND_WORDS))[:900]
    pairs = ", ".join(f"{a}/{b}" for a, b in CONFUSABLE)
    return f"이름·명령 목록: {vocab}\n소리가 비슷해 헷갈리는 짝: {pairs}\n받아쓴 말: {text}"


def clean_ai(out: str, text: str) -> str:
    """AI 대답에서 한 줄만 뽑고, 너무 달라졌으면(말을 지어냈으면) 버림."""
    line = (out or "").strip().splitlines()[0].strip().strip('"\'“”') if (out or "").strip() else ""
    line = re.sub(r"^(교정(된)? ?문장|받아쓴 말)\s*[:：]\s*", "", line)
    if not line or len(line) > len(text) * 1.6 + 8:
        return text
    if similarity(line, text) < 0.5:
        return text
    return line
