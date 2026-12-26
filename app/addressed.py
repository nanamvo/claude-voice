"""'나한테 한 말인가'를 가려서, 옆 사람과 이야기할 때 끼어들지 않게 (우리 코드).

친구와 대화할 때 비서가 아무 말에나 대답하던 문제의 공통 원인:
1. 호출 뒤 이어듣기(25초) 동안 들린 말은 누가 누구에게 한 말이든 다 비서 몫으로 처리함.
2. '클로드가 그러는데', '클로드한테 물어봐'처럼 비서 '이야기'를 해도 부른 것으로 침.
3. '아 진짜?', 'ㅋㅋ' 같은 짧은 반응에도 AI 가 대답함.
4. 비서가 말하는 중 친구가 '아니'라고 하면 고쳐 말하는 줄 알고 멈춤.

여기서는:
- 호출어 없이 들린 말은 '나한테 한 말'일 때만 받음:
  기다리던 질문의 대답 / 내 대답 직후(창 안) 한 말 / 그 뒤라도 분명한 부탁 말투의 명령.
- 나한테 한 말이 아닌 게 짧은 사이에 두 번 들리면 '사람끼리 대화 중'으로 보고 이어듣기를 닫음.
  그동안은 '클로드'라고 불러야만 대답하고, 고쳐 말하기 끼어들기도 끔.
- 기준(내 대답 뒤 몇 초까지 받을지)은 자동: 넘긴 말을 곧바로 '클로드 ...'로 다시 하면 넓히고,
  사람끼리 대화가 잡히면 조금 좁힘. 기록은 이 PC 안 파일(addressed.json)에 숫자만.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

from text_utils import WAKE_VARIANTS_EXTRA, normalize, similarity

log = logging.getLogger("addressed")

WINDOW = 8.0            # 내 대답이 끝나고 이 초 안에 한 말은 나한테 한 말로 봄 (자동으로 5~14초)
WIN_MIN, WIN_MAX = 5.0, 14.0
CHATTER_GAP = 30.0      # 이 초 안에 '나한테 한 말 아님'이 두 번이면 사람끼리 대화 중
CHATTER_HOLD = 90.0     # 그 뒤 이 초 동안은 불러야만 대답
FLOW_S = 8.0            # 최근 이 초 동안의 판정 흐름을 같이 봄 (한 문장만 따로 보지 않음)
CALLED_HOLD = 30.0      # 직접 부른 뒤 이 시간 안의 '아니 그거 말고 ○○'는 나한테 한 말

# 비서 '이야기'를 할 때 붙는 토씨 ('클로드가', '클로드한테'). 부를 때 쓰는 '야·아·님·씨'는 빠짐
MENTION_JOSA = ("한테서", "에게서", "이랑", "한테", "에게", "더러", "처럼", "보다", "하고", "께서",
                "가", "는", "은", "이", "를", "을", "도", "랑", "의", "만", "께")

# 웃음·맞장구만 있는 말
_LAUGH = re.compile(r"^(ㅋ+|ㅎ+|하+|하하+|크+|크크+|키+|키키+|헤+|헤헤+|흐+|흐흐+|ㅠ+|ㅜ+|와+|우와+|오+)$")
BACKCHANNEL = {"응", "웅", "어", "어어", "음", "음음", "네", "넹", "예", "그래", "그렇구나", "그치", "그쵸", "맞아", "맞네",
               "오", "오오", "아하", "아", "헐", "대박", "진짜", "진짜요", "ㅇㅇ", "ㅇㅋ", "오케이", "okay", "ok", "좋아",
               "그렇지", "그래그래", "응응", "와", "우와", "아니", "아냐", "에이", "설마", "정말", "레알", "ㄹㅇ",
               "미쳤다", "미친", "웃기네", "웃겨", "인정", "ㅇㅈ", "그니까", "그러니까", "그러게", "그치그치", "맞지"}

# 부탁하는 끝말 ('꺼줘', '줄여', '틀어 줄래?', '열어 주세요')
_REQUEST_END = re.compile(
    r"(줘|줘요|줘봐|주세요|주라|줄래|줄래요|줄수있어|줄수있어요|해|해봐|해라|해요|하자|합시다|켜|꺼|틀어|열어|닫아|멈춰|"
    r"올려|내려|줄여|키워|넘겨|넘어가|찾아|알려|보여|돌려|보내|읽어|불러|저장|그만|정지|재생|일시정지|다음|이전|"
    r"닫기|켜기|끄기|열기|실행|검색|해줄래|할래|해줄래요|가자|봐봐|들려)$")
# 묻는 끝말 (내 대답 직후 '그럼 내일은?' 같은 이어지는 질문)
_QUESTION_END = re.compile(r"(\?|까|까요|니|냐|나요|어때|어때요|야\?|뭐야|뭐예요|언제|어디|얼마|몇|누구|왜|은|는|요)$")

_lock = threading.Lock()


def _cands(wake_words) -> list[str]:
    return list(dict.fromkeys([w.lower() for w in (wake_words or [])] + WAKE_VARIANTS_EXTRA))


# 호출어 앞에 와도 부르는 말인 군말 ('음 클로드', '저기 클로드', '헤이 클로드')
_CALL_LEAD = {"음", "으음", "어", "아", "야", "헤이", "hey", "저기", "저", "오케이", "ok", "자", "그럼", "근데", "아니", "잠깐",
              "에이", "엄", "흠", "있잖아", "응", "네"}
# 호출어 바로 뒤에 오면 이야기 ('클로드 같은 AI', '클로드라는 거')
_LIKE_NEXT = {"같은", "같이", "라는", "이라는", "처럼", "보다", "만큼", "말고", "얘기", "이야기"}


def _is_wake_tok(tok: str, cands) -> bool:
    return any(similarity(tok, c) >= 0.85 for c in cands)


def wake_call(text: str, wake_words) -> str:
    """호출어가 들어간 말이 '부른 것'인지: 'call' / 'mention'(이야기) / ''(모름).
    부르는 말: 맨 앞(군말 뒤 포함), '클로드야', 또는 할 일 말 끝에 붙인 '볼륨 줄여 클로드'.
    이야기: '나 요즘 클로드 쓰는데', '유튜브에서 클로드 영상 봤어', '클로드 같은 AI', '클라우드에 올렸어'.
    (호출어 위치를 따져 보는 생각은 isair/jarvis 설명에서 얻음, 코드는 우리 것 — 그 저장소는 비상업 라이선스)"""
    toks = normalize(text).split()
    cands = [c for c in _cands(wake_words) if not c.isascii()]
    for i, tok in enumerate(toks):
        if tok.startswith("클라우드"):
            return "mention"               # '구글 클라우드', '클라우드에 올렸어' — 비슷하게 들려도 다른 낱말
        bare = _is_wake_tok(tok, cands)
        voc = any(tok.endswith(j) and len(tok) > len(j) and any(similarity(tok[:-len(j)], c) >= 0.8 for c in cands)
                  for j in ("야", "아", "님", "씨"))
        josa = (not bare and not voc) and any(
            tok.endswith(j) and len(tok) > len(j) + 1 and any(similarity(tok[:-len(j)], c) >= 0.8 for c in cands)
            for j in MENTION_JOSA + ("라는", "이라는"))
        if not (bare or voc or josa):
            continue
        if josa:
            return "mention"
        if voc:
            return "call"
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if nxt in _LIKE_NEXT:
            return "mention"
        lead = toks[:i]
        if all(t in _CALL_LEAD for t in lead):
            return "call"
        rest = " ".join(toks[:i] + toks[i + 1:])
        try:
            from commands import parse
            kind = parse(rest).kind
        except Exception:  # noqa: BLE001
            kind = "chat"
        if i == len(toks) - 1:
            return "call"                  # '볼륨 줄여 클로드', '오늘 기분 어때 클로드' — 말 끝에 붙여 부름
        told = re.search(r"(봤어|봤는데|봤다|했어|했는데|했다|대|래|더라|거든|잖아|는데|던데|었어|았어|였어)$", toks[-1])
        if kind not in ("chat", "empty") and not told:
            return "call"                  # '그 클로드 유튜브 꺼'(앞에 낱말이 잘못 붙음) — 시키는 말이면 부른 것
        return "mention"                   # '나 요즘 클로드 쓰는데', '너 클로드 알아?'
    return ""


# '클로드'와 소리가 비슷한 다른 낱말 (느슨한 호출어 귀가 잡는 것) — 정확한 받아쓰기에 이렇게 적혔으면 부른 게 아님
# (LiveKit WakeWord 2 의 hard-negative 생각을 우리 규칙으로, Apache-2.0 — 모델·코드는 안 씀)
HARD_NEG = ("클라우드", "클로버", "클로이", "블로그", "클래스", "크로스", "클로징", "클로즈", "클로저", "클러치", "글로벌",
            "골드", "콜드", "클로젯", "클로바", "크롤링", "클럽")


def hard_negative(text: str, wake_words) -> bool:
    """'클로버 먹을래', '블로그 봐', '클래스 몇 시야' — 비슷한 소리의 다른 낱말만 있고 진짜 호출어는 없음."""
    toks = normalize(text).split()
    cands = [c for c in _cands(wake_words) if not c.isascii()]
    neg = [t for t in toks if any(t.startswith(h) for h in HARD_NEG)]
    if any(_is_wake_tok(t, cands) or any(t.endswith(j) and _is_wake_tok(t[:-len(j)], cands) for j in ("야", "아"))
           for t in toks if t not in neg):
        return False
    return bool(neg)


def wake_mention(text: str, wake_words) -> bool:
    """호출어가 부르는 말이 아니라 '이야기'로만 나왔는지 ('클로드가 그러는데', '클로드한테 물어봐',
    '나 요즘 클로드 쓰는데', '클로드 같은 AI')."""
    if wake_call(text, wake_words) == "mention":
        return True
    toks = normalize(text).split()[:3]
    cands = [c for c in _cands(wake_words) if not c.isascii()]
    mention = False
    for tok in toks:
        if any(similarity(tok, c) >= 0.85 for c in cands):
            return False                    # 그냥 '클로드' / '클로드야' -> 부른 것
        for j in ("야", "아", "님", "씨"):
            if tok.endswith(j) and len(tok) > len(j) and any(similarity(tok[:-len(j)], c) >= 0.8 for c in cands):
                return False
        for j in MENTION_JOSA:
            if tok.endswith(j) and len(tok) > len(j) + 1 \
                    and any(similarity(tok[:-len(j)], c) >= 0.8 for c in cands):
                mention = True
                break
    return mention


_CORRECTION = re.compile(r"^(?:아니\s*그게\s*아니라|그게\s*아니라|아니라|아니고|아니야|아니요|아니|아냐|아뇨)?\s*[,.!~ ]*"
                         r"(?:그거|그게|그건|이거|저거)?\s*(?:말고|아니고|아니라)\s*\S")
_NO_THEN = re.compile(r"^(?:아니|아니야|아니요|아냐|아뇨)\s*[,.!~ ]*\s*\S+")


# 내 대답에 이어서 하는 말의 시작 ('그럼 내일은?', '그리고 크롬도', '또', '그거 다시', '아니 그거')
_CONTINUE = re.compile(r"^(?:그럼|그러면|그리고|그럼\s*이제|또|다시|그거|그건|아니\s*그거|그\s*다음|다음|내일|모레|어제|이번|저번|"
                       r"더|조금|좀\s*더|하나\s*더|한\s*번\s*더)(?:\s|$|은|는|도|요)")
# 옆 사람에게 하는 말 꼴 (부르는 말·남 이야기·감탄·안부) — 애매하면 받지 않음
_SIDE = [
    re.compile(r"^(?:야|얌마|너|니가|네가|넌|너는|님아)(?:\s|$)"),
    re.compile(r"(?:걔|쟤|얘|그\s*사람|그\s*형|그\s*누나|그\s*언니|그\s*오빠|선배|팀장님|엄마가|아빠가)(?:가|는|이|도|랑|한테|이랑)?(?:\s|$)"),
    re.compile(r"(?:웃기|대박|미쳤|헐|ㅋㅋ|ㅎㅎ|개웃|레전드|실화)"),
    re.compile(r"(?:밥\s*먹었어|먹을래|먹자|어디야|어디\s*가|갈래|올래|잤어|가자)\??$"),
    re.compile(r"(?:봐봐|이거 봐|저거 봐|들어 봐|들어봐)"),
]


def continues(text: str) -> bool:
    """내 대답에 이어서 하는 말로 시작하는지."""
    return bool(_CONTINUE.match(normalize(text)))


_REF_ONLY = re.compile(r"^(?:그거|그건|아니\s*그거)(?:\s|$|은|는|도|요)")


def continues_strong(text: str) -> bool:
    """'그럼', '그리고', '내일은'처럼 비서에게 이어 하는 꼴 — '그거 어디서 봐?'처럼 '그거'로만 시작하는 건 뺌
    (방금 옆 사람과 얘기하던 흐름이면 '그거'는 그 사람 이야기를 가리킬 때가 많음)."""
    n = normalize(text)
    return bool(_CONTINUE.match(n)) and not _REF_ONLY.match(n)


def side_talk(text: str) -> bool:
    """옆 사람에게 하는 말 꼴인지 (명령·나에게 하는 질문이 아닌 것). 애매하면 False."""
    n = normalize(text)
    return any(p.search(n) for p in _SIDE)


def looks_correction(text: str) -> bool:
    """'아니 그거 말고 ○○', '그거 말고 ○○', '아니 ○○ 틀어줘' — 방금 한 일을 고쳐 말함."""
    n = normalize(text)
    return bool(_CORRECTION.match(n) or (_NO_THEN.match(n) and len(n.split()) >= 2))


def only_reaction(text: str) -> bool:
    """웃음·맞장구만 있는 말 ('ㅋㅋ', '아 진짜?', '헐 대박')."""
    toks = [t for t in normalize(text).split() if t]
    if not toks:
        return True
    return all(t in BACKCHANNEL or _LAUGH.match(t) for t in toks)


def looks_request(text: str) -> bool:
    """부탁하는 말투로 끝나는지 ('볼륨 줄여', '그거 꺼줘', '다음 영상 틀어 줄래')."""
    flat = normalize(text).replace(" ", "")
    flat = re.sub(r"(좀|빨리|얼른|한번|한 번|다시)$", "", flat)
    return bool(flat) and bool(_REQUEST_END.search(flat))


_DEVICE = re.compile(r"(꺼|켜|틀어|줄여|올려|낮춰|키워|멈춰|정지|재생|닫아|열어|넘겨|돌려|일시정지|저장|검색|찾아|볼륨|소리|화면|창|영상|음악|노래)")


def device_request(text: str) -> bool:
    """컴퓨터에 시키는 부탁 ('그거 꺼줘', '소리 좀 키워') — 규칙으로 할 일을 못 잡았어도."""
    return looks_request(text) and bool(_DEVICE.search(normalize(text).replace(" ", "")))


def looks_question(text: str) -> bool:
    t = (text or "").strip()
    return t.endswith("?") or bool(_QUESTION_END.search(normalize(t).replace(" ", "")))


class Gate:
    """이어듣기 중(호출어 없이) 들린 말을 받을지 정함. 기준은 자동으로 맞춤."""

    def __init__(self, path=None):
        self._path = path
        self.window = WINDOW
        self._others: list[float] = []      # 나한테 한 말이 아니었던 때
        self._dropped: list[tuple[float, str]] = []
        self.chatter_until = 0.0
        self.called_at = 0.0
        self._flow: list[tuple[float, int]] = []   # (때, +1 나한테 / -1 옆 사람에게)
        self._load()

    # -- 저장 (숫자만)
    def _load(self) -> None:
        if not self._path:
            return
        try:
            d = json.loads(self._path.read_text(encoding="utf-8"))
            w = float(d.get("window", WINDOW))
            self.window = min(WIN_MAX, max(WIN_MIN, w))
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self) -> None:
        if not self._path:
            return
        try:
            self._path.write_text(json.dumps({"window": round(self.window, 2)}), encoding="utf-8")
        except OSError:
            pass

    # -- 판단
    def chatter(self, now: float | None = None) -> bool:
        return (now or time.time()) < self.chatter_until

    def flow(self, now: float | None = None) -> str:
        """최근 8초 판정 흐름: 'side' = 방금 옆 사람과 얘기함, 'mine' = 방금 나와 주고받음, '' = 모름.
        (한 문장 점수에 최근 흐름을 곱하는 생각은 SAS 논문(arXiv 2604.08412)을 참고, 코드는 우리 것)"""
        now = now or time.time()
        fl = [(t, v) for t, v in getattr(self, "_flow", []) if now - t <= FLOW_S]
        self._flow = fl
        if not fl:
            return ""
        score = sum(v * (1.0 - (now - t) / FLOW_S * 0.5) for t, v in fl)
        last = fl[-1][1]
        if last < 0 and score < 0:
            return "side"
        if last > 0 and score > 0:
            return "mine"
        return ""

    def _mark(self, v: int, now: float) -> None:
        self._flow = [(t, x) for t, x in getattr(self, "_flow", []) if now - t <= FLOW_S] + [(now, v)]

    def decide(self, text: str, since_reply: float, asked: bool, pending: bool, command: bool,
               now: float | None = None) -> tuple[bool, str]:
        """(받을지, 이유). since_reply: 내 말(또는 내가 처리한 차례)이 끝난 뒤 몇 초.
        asked: 내 마지막 말이 질문이었는지. command: 규칙으로 할 일이 잡혔는지."""
        now = now or time.time()
        if pending:
            return True, "기다리던 질문의 대답"
        talk = self.chatter(now)
        win = self.window * (0.6 if talk else 1.0)
        recent = since_reply <= win
        if only_reaction(text):
            if asked and since_reply <= max(win, 6.0):
                return True, "내 질문에 대한 짧은 대답"
            return False, "웃음·맞장구만 있음"
        if (command or device_request(text)) and looks_request(text) and not talk:
            return True, "분명한 부탁"
        if recent and not command and not asked and not continues(text) and side_talk(text):
            return False, "옆 사람에게 한 말 같음"
        flow = self.flow(now)
        if flow == "side" and not command and not asked and not continues_strong(text) and not device_request(text) \
                and not self.called_recently(within=FLOW_S, now=now):
            return False, "방금 옆 사람과 얘기하던 흐름"
        if recent and (command or looks_request(text) or looks_question(text) or asked):
            return True, "내 대답 직후 이어서 한 말"
        if talk and since_reply <= max(win, 6.0) and self.called_recently(now=now) and looks_correction(text):
            return True, "방금 부른 차례에 고쳐 말함"
        if talk and flow == "mine" and recent and self.called_recently(now=now) and (continues(text) or looks_question(text)) \
                and len(normalize(text).replace(" ", "")) <= 20:
            return True, "부른 뒤 나와 주고받는 중"
        if talk:
            return False, "사람끼리 대화 중"
        if recent and len(normalize(text).replace(" ", "")) <= 12:
            return True, "내 대답 직후 짧게 한 말"
        return False, "내 대답 뒤 한참 지나서 한 부탁 아닌 말"

    def note_other(self, text: str, now: float | None = None) -> bool:
        """나한테 한 말이 아니었음을 기록. 사람끼리 대화가 막 잡혔으면 True."""
        now = now or time.time()
        with _lock:
            self._others = [t for t in self._others if now - t < CHATTER_GAP] + [now]
            self._streak = 0
            self._mark(-1, now)
            self._dropped = [(t, s) for t, s in self._dropped if now - t < 20] + [(now, text)]
            started = len(self._others) >= 2 and not self.chatter(now)
            if len(self._others) >= 2:
                self.chatter_until = now + CHATTER_HOLD
            if started:
                self.window = max(WIN_MIN, self.window - 0.3)
                self._save()
        if started:
            log.info("사람끼리 대화 중인 것 같아 '클로드'라고 부를 때만 대답 (%.0f초)", CHATTER_HOLD)
        return started

    def note_ambient(self, now: float | None = None) -> None:
        """부르지 않은 말이 들림 (잠든 동안). 잦으면 사람끼리 대화 중."""
        now = now or time.time()
        with _lock:
            self._others = [t for t in self._others if now - t < CHATTER_GAP] + [now]
            if len(self._others) >= 3:
                self.chatter_until = max(self.chatter_until, now + CHATTER_HOLD)

    def woke_with(self, command: str, now: float | None = None) -> bool:
        """넘긴 말을 곧바로 '클로드 ...'로 다시 했으면 잘못 넘긴 것 -> 받는 창을 넓힘."""
        now = now or time.time()
        c = normalize(command).replace(" ", "")
        if not c:
            return False
        with _lock:
            for t, s in self._dropped:
                s2 = normalize(s).replace(" ", "")
                if now - t < 20 and s2 and (c in s2 or s2 in c or similarity(c, s2) >= 0.6):
                    self._dropped = []
                    self._others = self._others[:-1]
                    self.window = min(WIN_MAX, self.window + 1.0)
                    self.chatter_until = 0.0
                    self._save()
                    log.info("방금 넘긴 말을 다시 불러서 해서, 대답 뒤 받는 시간을 %.1f초로 늘림", self.window)
                    return True
        return False

    def called(self, now: float | None = None) -> None:
        """'클로드'라고 직접 불렀음 (그 차례에선 '아니 그거 말고 ○○'도 나한테 한 말)."""
        self.called_at = now or time.time()
        self._mark(+1, self.called_at)

    def called_recently(self, within: float = CALLED_HOLD, now: float | None = None) -> bool:
        at = getattr(self, "called_at", 0.0)
        return bool(at) and (now or time.time()) - at <= within

    def addressed_now(self, now: float | None = None) -> None:
        """'클로드'라고 불렀으면 지금은 나한테 하는 이야기."""
        now = now or time.time()
        with _lock:
            self._others = []           # 사이에 진짜 주고받기가 있었으면 처음부터 다시 셈
            self._mark(+1, now)
            self._streak = getattr(self, "_streak", 0) + 1
            if self._streak >= 2 and self.chatter_until > now:
                # 옆 사람 말 없이 나와 두 번 이어서 주고받았으면 사람끼리 대화는 끝난 것
                self.chatter_until = 0.0
                log.info("나와 이어서 대화해서 '사람끼리 대화 중'을 풂")


_ASKED = re.compile(r"(\?|까요|까|나요|래요|할래|볼래요|드릴까요|맞아요|맞나요|괜찮아요|어때요|어떠세요|할까요|세요\?)$")


def asked_question(reply: str) -> bool:
    """내 마지막 말이 되묻는 말이었는지 ('더 볼까요?', '○○ 맞아요?')."""
    t = (reply or "").strip().rstrip(".!~ ")
    return bool(t) and bool(_ASKED.search(t.replace(" ", "")))
