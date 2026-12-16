"""서버 '두뇌': 받아쓴 말 -> 할 일 고르기 -> 서버에서 할 일은 여기서, PC 조작은 PC 손님에게.

집 PC 가 꺼져 있어도 대화·메모·알림·시간·계산은 여기서 됩니다.
기존 PC 프로그램의 말 알아듣기(app/correct.py, app/commands.py)를 그대로 씁니다."""
from __future__ import annotations

import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import commands  # noqa: E402
import convo_memory  # noqa: E402
from correct import local_fix  # noqa: E402
from colloquial import glossary_hint  # noqa: E402
from korean_time import parse_reminder, say_duration, say_repeat, say_time  # noqa: E402
from text_utils import is_no, is_yes, similarity  # noqa: E402

# 서버가 두뇌라서 대화를 더 오래 간직 (집 PC 판은 30마디·하루)
convo_memory.KEEP = 600
convo_memory._DROP_SEC = 14 * 86400

log = logging.getLogger("brain")

# 서버에서 바로 하는 일 (PC 가 없어도 됨)
SERVER_KINDS = {"search", "memo_add", "memo_read", "recipe_forget", "time", "date", "calc", "reminder", "reminder_ask",
                "reminder_list", "reminder_cancel", "reminder_extend", "reminder_move", "reminder_again", "chat", "web_answer", "help", "thanks", "hush", "empty",
                "wake_only", "version", "repeat", "recall", "schedule", "talk_style"}

USER = os.environ.get("CLAUDE_VOICE_USER", "지훈")

SYSTEM = f"""너는 '클로드'라는 이름의 음성 비서야. {USER}님이 휴대폰·웹·집 PC 어디서든 너를 불러. 네 대답은 소리로 읽혀.
- 항상 정중한 존댓말 한국어로, 핵심만 1~3문장. 목록·마크다운·이모지 없이 말하듯이.
- 첫 문장에 결론. 얼버무리거나 군말하지 않는다. 할 말을 다 했으면 멈춘다.
- 앞 대화를 기억하고 "그거", "아까 말한 거"는 앞 대화에서 찾는다. 짧은 반응("아 진짜?", "그렇구나")엔 한두 마디로 받아 준다.
- 되물을 땐 하나만. 보내기·결제·삭제처럼 되돌리기 어려운 일은 하기 전에 한 번 확인한다.
- 줄임말·신조어·게임 용어를 알아듣되 따라 쓰지 않는다.
- 말은 음성 받아쓰기라 소리가 비슷한 다른 글자로 적혔을 수 있다. 소리가 비슷한 말로 이해한다.
- {USER}님이 자기 하루·기분·계획 얘기를 하면 정보를 늘어놓지 말고, 한 마디로 받아 준 뒤 짧은 질문 하나로 대화를 이어 간다. 일을 시키는 말엔 묻지 말고 바로 답한다.
- 앞 대답 끝에 (끊김)이 있으면 {USER}님이 중간에 끊은 것이다. 하던 말을 다시 하지 말고 새 말에 바로 답한다.
- 모르는 것은 모른다고 말한다. 지어내지 않는다."""


def _now_rounded() -> str:
    """10분 단위 시각: 대화 지시문이 1분마다 바뀌면 AI 쪽 재사용(캐시)이 안 돼서. 정확한 시각은 '몇 시야'가 따로 답함."""
    n = datetime.now()
    return f"{n:%Y-%m-%d %H}:{n.minute // 10 * 10:02d}"


_SENT_END = re.compile(r"[.!?。…]+(?=\s)|\n+")


SCHEDULE = re.compile(r"(일정|약속|스케줄|캘린더|회의|미팅)")


_WAKE_PC = re.compile(r"^\s*(?:우리\s*)?(?:집\s*)?(?:pc|피씨|피시|컴퓨터|컴|데스크탑|데스크톱)\s*(?:전원\s*)?(?:좀\s*)?"
                      r"(?:켜(?!져)|깨워|부팅)", re.IGNORECASE)


@dataclass
class Result:
    say: list[str] = field(default_factory=list)
    to_pc: str = ""          # PC 손님에게 넘길 말 (원래 말 그대로)
    streamed: list = field(default_factory=list)   # 이미 문장마다 말한 것
    pending: dict | None = None
    end: bool = False        # 대화를 끝내는 말 ("됐어", "ㅇㅋ") -> 웹 앱이 다시 듣지 않음
    wait: bool = False       # "잠깐만" -> 말없이 조금 더 길게 들음
    link: dict | None = None  # 집 PC 가 꺼져 있을 때 이 기기에서 누를 링크 {"label", "url"}


# 대화를 마무리하거나 맞장구만 치는 짧은 말 (AI 를 부르지 않고 바로 처리: 빠르고, 비서가 쓸데없이 말을 잇지 않게)
_ENDERS = re.compile(r"(아니\s*|이제\s*)?(됐어|됐어요|됐다|괜찮아|괜찮아요|괜찮습니다)|끝|끝내|끝내자|"
                     r"나중에\s*(얘기|이야기)?\s*(하자|해|할게)|아냐|아니야|ㄴㄴ|노노")
_ACKS = re.compile(r"(응|웅|네|넵|예|ㅇㅇ|ㅇㅋ|오케이|오키|알겠어|알았어|알겠어요|알았어요|알겠습니다|좋아|좋아요|그래|그래요)"
                   r"(\s*(알겠어|알았어|고마워|좋아))?")
_WAIT = re.compile(r"(잠깐|잠시)\s*(만)?\s*(요|기다려\s*(봐|줘)?)?|기다려\s*(봐|줘)?")


def _here_link(kind: str, p: dict, text: str) -> dict | None:
    """PC 가 꺼졌을 때 휴대폰·웹에서 대신 누를 수 있는 링크 (자동으로 열지 않고, 누르면 열림).
    주소는 서버가 직접 만든 유튜브 검색 주소이거나, 말한 사이트의 https 주소만."""
    from urllib.parse import quote
    q = ""
    if kind == "youtube" and p.get("query"):
        q = p["query"]
    elif kind == "open_app" and commands.play_ask(text) and p.get("name"):
        q = p["name"]
    if q:
        return {"label": f"유튜브에서 '{q[:40]}' 보기", "url": "https://www.youtube.com/results?search_query=" + quote(q)}
    url = p.get("url") or ""
    if kind == "open_site" and re.fullmatch(r"https://[a-z0-9.-]+(/[^\s]*)?", url):
        return {"label": f"{p.get('name') or url} 열기", "url": url}
    return None


# '아니 부거 말고 버거', '부거가 아니라 버거라고', '버거 아니고 부거'
_FIX_PAIR = re.compile(r"(?:아니\s*,?\s*|아니야\s*,?\s*|아뇨\s*,?\s*)?(.+?)\s*(?:말고|(?:가|이)?\s*아니라|(?:가|이)?\s*아니고)\s*"
                       r"(.+?)(?:\s*(?:이)?라고(?:요|했잖아|했어)?|\s*(?:이)?요)?")
# '아니 버거라고', '아니 부거라니까' (앞 말에서 소리가 비슷한 낱말을 찾아 바꿈)
_FIX_SAID = re.compile(r"(?:아니\s*,?\s*|아니야\s*,?\s*|아뇨\s*,?\s*)(.+?)\s*(?:이)?(?:라고(?:요|했잖아|했어)?|라니까(?:요)?)")


def _heard_file() -> Path:
    from config import data_dir
    return data_dir() / "heard_terms.json"


def _load_heard_terms() -> list[str]:
    import json
    try:
        v = json.loads(_heard_file().read_text(encoding="utf-8"))
        return [x for x in v if isinstance(x, str)][:30]
    except (OSError, ValueError):
        return []


def _add_heard_term(terms: list[str], word: str) -> None:
    import json
    word = " ".join(word.split())[:30]
    if not word:
        return
    if word in terms:
        terms.remove(word)
    terms.insert(0, word)
    del terms[30:]
    try:
        _heard_file().write_text(json.dumps(terms, ensure_ascii=False), encoding="utf-8")
    except OSError:
        log.warning("고쳐 들은 낱말 저장 실패")


def _bare(text: str) -> str:
    return re.sub(r"^(클로드|클로드야)\s*", "", re.sub(r"[\s.!?~,]+$", "", (text or "").strip()))


class Brain:
    def __init__(self, ask_ai, reminders=None, pc_online=lambda: False, ask_stream=None,
                 weather=None, web=None):
        """ask_ai(system, messages) -> str. ask_stream(system, messages) -> 글 조각들 (있으면 문장마다 바로 말함).
        reminders: app/reminders.Reminders."""
        self.ask_ai = ask_ai
        self.ask_stream = ask_stream
        self._on_part = None
        self.weather = weather      # weather(text) -> 말 (Open-Meteo)
        self.web = web              # web(system, messages) -> 말 (웹 검색, Claude 키가 있을 때만), 없으면 None
        self.names: list[str] = []   # 집 PC 가 알려 준 자주 부르는 이름 (받아쓰기 힌트·고쳐 듣기)
        self.reminders = reminders
        self.pc_online = pc_online
        self.last_reply = ""
        self.last_heard = ""         # 바로 앞에 지훈님이 한 말 (고쳐 말하기에 씀)
        self.pending: dict | None = None
        self.heard_terms: list[str] = _load_heard_terms()   # 고쳐 말해서 배운 낱말 (받아쓰기 힌트로만)

    # -------------------------------------------------------------- 받아쓰기 힌트
    _JOSA = re.compile(r"(에서|으로|이랑|한테|하고|까지|부터|처럼|이나|을|를|이|가|은|는|도|에|로|만|랑|의|께)$")
    _NOT_TERM = re.compile(r"(줘|줄래|해|해요|해라|어|아|야|요|냐|니|까|다|지|게|래|자|세요|주세요|할래|볼래|있어|없어|봐|켜|꺼|틀어)$")
    _COMMON = {"지금", "오늘", "내일", "어제", "그거", "이거", "저거", "진짜", "정말", "어떻게", "언제", "어디",
               "누구", "무슨", "그냥", "너무", "조금", "아까", "다시", "클로드", "그리고", "근데", "그래서",
               "영상", "노래", "음악", "검색", "메모", "알림", "날씨", "시간", "일정", "정도", "하나", "이번", "다음"}

    def stt_terms(self, sec: float = 900, limit: int = 15) -> list[str]:
        """받아쓰기 힌트: 방금 지훈님이 직접 말한 낱말(이미 받아쓴 것) + 집 PC 가 알려 준 이름.
        방금 말한 드문 이름("부거", 노래 제목)을 이어서 말할 때 같은 글자로 알아듣게.
        대답 글이나 메모는 넣지 않음 (받아쓰기 쪽에 새로 보내는 정보가 없게)."""
        words: list[str] = []
        for who, t in reversed(convo_memory.recent(sec, 12)):
            if who != "user":
                continue
            for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", t):
                w = self._JOSA.sub("", w) if len(w) > 2 else w
                if len(w) < 2 or w in self._COMMON or self._NOT_TERM.search(w) or w.isdigit():
                    continue
                if w not in words:
                    words.append(w)
            if len(words) >= limit:
                break
        return list(dict.fromkeys(self.heard_terms[:10] + words[:limit] + self.names))

    # -------------------------------------------------------------- 진입점
    def handle(self, heard: str, on_part=None, remember: bool = True, unsure: list[str] | None = None,
               stop=None) -> Result:
        """on_part(문장): 대답 AI 를 흘려 받을 때 문장이 끝나는 대로 부름 (그 문장은 r.say 에 안 넣고 r.streamed 에).
        remember=False: 대화 기록은 부른 쪽이 따로 남김 (집 PC 는 자기가 한 말을 'turn'으로 알려 줌)."""
        self._on_part, self._keep = on_part, remember
        self._unsure = [w for w in (unsure or []) if w]
        self._stop = stop         # threading.Event: 지훈이 대답 중간에 끊으면 AI 받기도 멈춤
        try:
            return self._handle(heard)
        finally:
            self._on_part, self._keep, self._unsure, self._stop = None, True, [], None

    def _handle(self, heard: str) -> Result:
        text = local_fix(heard or "", self.names).strip()
        r = Result()
        if not text:
            return r
        if self.pending:
            pd, self.pending = self.pending, None
            if self._pending(pd, text, r):
                if r.pending:
                    self.pending = r.pending      # 되물음에 또 되물음 (아니요 -> 몇 시로?)
                self._remember(text, r)
                return r
        if self._short_turn(text, r):
            return r
        fixed = self._heard_fix(text)
        if fixed:
            text, said = fixed
            if self._on_part:
                self._on_part(said)
                r.streamed.append(said)
            else:
                r.say.append(said)
        self.last_heard = text
        if _WAKE_PC.search(text):
            # 꺼진 PC 는 비서가 없으니 PC 로 보낼 수 없음: 켜졌으면 그렇다고, 꺼졌으면 켜는 화면으로
            if self.pc_online():
                r.say.append("집 PC는 이미 켜져 있어요.")
            else:
                r.link = {"label": "PC 전원 열기", "url": "/power"}
                r.say.append("집 PC가 꺼져 있어요. 'PC 전원' 화면에서 켜기를 누르시면 공유기로 켜는 방법이 나와요.")
            self._remember(text, r)
            return r
        it = commands.parse(text)
        kind, p = it.kind, it.params
        if kind == "chat":
            kind = self._chat_kind(text)
        log.info("들은 말 %r -> %s%s", text, kind, f" (흔들린 낱말 {len(self._unsure)}개)" if self._unsure else "")
        if kind not in SERVER_KINDS:
            if self.pc_online():
                r.to_pc = text if fixed else heard   # 고쳐 들었으면 고친 말을 PC 로
            elif _here_link(kind, p, text):
                r.link = _here_link(kind, p, text)
                r.say.append("집 PC가 꺼져 있어서, 여기서 바로 볼 수 있게 링크를 띄웠어요.")
            else:
                r.say.append("그건 집 PC에서 하는 일인데, 지금 PC가 꺼져 있어요. 대화나 메모, 알림은 여기서 바로 돼요.")
            return r
        getattr(self, "_" + kind, self._chat)(p, text, r)
        if r.pending:
            self.pending = r.pending
        self._remember(text, r)
        return r

    def _heard_fix(self, text: str) -> tuple[str, str] | None:
        """'아니 부거 말고 버거' / '아니 버거라고' — 앞 말을 잘못 받아쓴 걸 고쳐 준 말이면 (고친 앞 말, 짧은 대답).
        고친 낱말은 다음부터 받아쓰기 힌트로 보냄 (다른 말을 억지로 바꾸지는 않음)."""
        prev = self.last_heard
        if not prev:
            return None
        b = _bare(text)
        m = _FIX_PAIR.fullmatch(b)
        if m:
            wrong, right = m.group(1).strip(), m.group(2).strip()
            if wrong not in prev or len(wrong.split()) > 3 or len(right.split()) > 3 or wrong == right \
                    or similarity(wrong, right) < 0.6:
                return None
        else:
            m = _FIX_SAID.fullmatch(b)
            if not m:
                return None
            right = m.group(1).strip()
            if len(right.split()) > 3:
                return None
            wrong, best = "", 0.0
            toks = prev.split()
            n = len(right.split())
            for i in range(len(toks) - n + 1):
                win = " ".join(toks[i:i + n])
                core = self._JOSA.sub("", win) if len(win) > 2 else win
                sc = similarity(core, right)
                if sc > best and core != right:
                    wrong, best = core, sc
            if not wrong or best < 0.6:
                return None
        last = right.split()[-1]
        if self._NOT_TERM.search(last) or re.search(r"(달|하|틀|켜|열|꺼)$", last):
            return None          # '노래 틀어 달라고'처럼 낱말이 아니라 부탁을 다시 한 말
        new = prev.replace(wrong, right, 1)
        _add_heard_term(self.heard_terms, right)
        log.info("고쳐 들음: 앞 말의 낱말 하나를 바꿔 다시 처리")
        return new, f"아, {right} 말씀이셨군요."

    def _short_turn(self, text: str, r: Result) -> bool:
        """"잠깐만", "됐어", "ㅇㅋ" 같은 짧은 말. 처리했으면 True."""
        b = _bare(text)
        if _WAIT.fullmatch(b):
            r.wait = True
            return True
        if _ENDERS.fullmatch(b):
            r.end = True
            r.say.append("네.")
            return True
        if _ACKS.fullmatch(b) and not self.last_reply.rstrip().endswith("?"):
            r.end = True          # 묻지 않은 말에 '응/오케이' -> 대답을 덧붙이지 않고 대화 마무리
            return True
        return False

    def _remember(self, text: str, r: Result) -> None:
        if (r.say or r.streamed) and getattr(self, "_keep", True):
            self.last_reply = " ".join(r.streamed + r.say)
            convo_memory.add("user", text)
            convo_memory.add("assistant", self.last_reply)

    def _pending(self, pd: dict, text: str, r: Result) -> bool:
        """되물은 것에 대한 대답이면 처리하고 True."""
        if pd["type"] == "reminder_ask":
            pr = parse_reminder(text)
            if pr:
                label = pr.label if pr.label not in ("알림", "") else (parse_reminder(pd["request"] + " 1분 뒤") or pr).label
                self._reminder({"due": pr.due, "label": label, "kind": pr.kind, "repeat": pr.repeat}, text, r)
                return True
            if is_no(text):
                r.say.append("알겠어요.")
                return True
            return False
        if pd["type"] == "memo_confirm":
            if is_yes(text):
                self._memo_write(pd, r)
                return True
            if is_no(text):
                r.pending = {"type": "retry"}
                r.say.append("그럼 다시 한 번 말씀해 주세요.")
                return True
            return False
        if pd["type"] == "reminder_confirm":
            if is_yes(text):
                self._unsure = []
                self._reminder({"due": datetime.fromisoformat(pd["due"]), "label": pd["label"],
                                "kind": pd["kind"], "repeat": pd.get("repeat", "")}, text, r)
                return True
            if is_no(text):
                r.pending = {"type": "reminder_ask", "request": pd["request"]}
                r.say.append("몇 시에, 또는 몇 분 뒤에 알려 드릴까요?")
                return True
            return False
        if pd["type"] == "memo_forget_ask":
            if is_no(text):
                r.say.append("그대로 둘게요.")
                return True
            word = re.sub(r"\s*(메모|거|것)?\s*(요|을|를|은|는)?\s*(지워|삭제)?\s*(줘|주세요)?$", "", _bare(text)).strip()
            if not word or len(word) > 30:
                return False
            if re.fullmatch(r"(방금|아까|마지막|최근)\s*(거|것|꺼)?", word):
                self._recipe_forget({"last": True}, text, r)
            else:
                self._recipe_forget({"phrase": word}, text, r)
            return True
        if pd["type"] == "memo_clear":
            if is_yes(text):
                n = len(convo_memory.memo_forget(None, everything=True))
                r.say.append(f"메모 {n}개를 다 지웠어요." if n else "지울 메모가 없어요.")
            else:
                r.say.append("그대로 둘게요.")
            return True
        return False

    # -------------------------------------------------------------- 서버에서 하는 일
    def _shaky(self, part: str) -> list[str]:
        return [w for w in getattr(self, "_unsure", []) if w in part]

    def _memo_add(self, p, text, r):
        if self._shaky(p["text"]):
            r.pending = {"type": "memo_confirm", "text": p["text"], "fact": bool(p.get("fact"))}
            r.say.append(f"제가 '{p['text']}'(이)라고 들었는데, 이렇게 적을까요?")
            return
        self._memo_write(p, r)

    def _memo_write(self, p, r):
        from config import data_dir
        with open(data_dir() / "memo.txt", "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%m-%d %H:%M}\t{p['text']}\n")
        r.say.append(f"기억해 둘게요. {p['text']}." if p.get("fact") else f"메모했어요. {p['text']}.")

    def _memo_read(self, p, text, r):
        items = convo_memory.memo_lines(3)
        r.say.append("메모한 게 없어요." if not items else "최근 메모는 " + ", ".join(items) + "예요.")

    def _recipe_forget(self, p, text, r):
        if p.get("all"):
            r.pending = {"type": "memo_clear"}
            r.say.append("기억해 둔 메모를 전부 지울까요? 되돌릴 수 없어요.")
            return
        if p.get("ask"):
            r.pending = {"type": "memo_forget_ask"}
            r.say.append("어떤 메모를 지울까요? 들어 있는 낱말 하나만 말씀해 주세요.")
            return
        if p.get("last"):
            gone = convo_memory.memo_forget_last()
            r.say.append(f"방금 메모 '{gone[0][:30]}'를 지웠어요." if gone else "지울 메모가 없어요.")
            return
        gone = convo_memory.memo_forget(p.get("name") or p.get("phrase"), bool(p.get("all")))
        if not gone:
            r.say.append("그런 걸 기억해 둔 게 없어요.")
        elif len(gone) == 1:
            r.say.append(f"'{gone[0][:30]}' 메모를 잊었어요.")
        else:
            r.say.append(f"메모 {len(gone)}개를 잊었어요.")

    def _time(self, p, text, r):
        now = datetime.now()
        r.say.append(f"지금 {say_time(now, now)}이에요.")

    def _date(self, p, text, r):
        now = datetime.now()
        r.say.append(f"오늘은 {now.month}월 {now.day}일 {'월화수목금토일'[now.weekday()]}요일이에요.")

    def _calc(self, p, text, r):
        r.say.append(p["say"])

    def _reminder(self, p, text, r):
        if not self.reminders:
            r.say.append("알림 기능이 아직 준비되지 않았어요.")
            return
        due = p["due"]
        if any(re.search(r"\d|시|분|반|일|후|뒤", w) for w in self._shaky(text)):
            # 시간이 흔들리게 들렸으면 맞추기 전에 한 번 확인
            r.pending = {"type": "reminder_confirm", "due": due.isoformat(), "label": p["label"], "repeat": p.get("repeat", ""),
                         "kind": p["kind"], "request": text}
            r.say.append(f"{say_time(due, datetime.now())}에 알려 드리는 거 맞아요?")
            return
        repeat = p.get("repeat", "")
        if repeat:
            self.reminders.add(due, p["label"], p["kind"], repeat)
        else:
            self.reminders.add(due, p["label"], p["kind"])
        now = datetime.now()
        if repeat:
            r.say.append(f"{say_repeat(due, repeat)}에 알려 드릴게요. 휴대폰이나 PC 어디서든 울려요.")
        elif p["kind"] == "timer":
            r.say.append(f"{say_duration(due - now)} 타이머 맞췄어요.")
        else:
            r.say.append(f"{say_time(due, now)}에 알려 드릴게요. 휴대폰이나 PC 어디서든 울려요.")

    def _reminder_ask(self, p, text, r):
        from reminders import ask_reply
        r.pending = {"type": "reminder_ask", "request": p["request"]}
        r.say.append(ask_reply(p["request"]))

    def _reminder_list(self, p, text, r):
        from reminders import list_reply
        r.say.append(list_reply(self.reminders.upcoming() if self.reminders else [], left=bool(p.get("left"))))

    def _reminder_extend(self, p, text, r):
        from reminders import extend_reply
        if not self.reminders:
            r.say.append("알림 기능이 아직 준비되지 않았어요.")
            return
        how, item = self.reminders.extend(p["minutes"])
        r.say.append(extend_reply(how, item, p["minutes"]))

    def _talk_style(self, p, text, r):
        import talk_style
        _, said = talk_style.apply(p)
        r.say.append(said)

    def _reminder_cancel(self, p, text, r):
        from reminders import cancel_reply
        n = self.reminders.cancel(p.get("all", False), p.get("at", ""), p.get("label", ""), p.get("span"),
                                  p.get("kind", "")) if self.reminders else 0
        r.say.append(cancel_reply(n, p))

    def _reminder_move(self, p, text, r):
        from reminders import move_reply
        due = p["due"] if isinstance(p["due"], datetime) else datetime.fromisoformat(p["due"])
        r.say.append(move_reply(self.reminders.move(p, due) if self.reminders else None, p))

    def _reminder_again(self, p, text, r):
        from reminders import again_reply
        r.say.append(again_reply(self.reminders.again() if self.reminders else None))

    def _help(self, p, text, r):
        r.say.append("대화, 메모와 기억, 알림과 타이머, 시간과 계산은 어디서든 돼요. "
                     "유튜브나 프로그램처럼 PC를 만지는 일은 집 PC가 켜져 있을 때 해요.")

    def _thanks(self, p, text, r):
        r.say.append("천만에요.")

    def _repeat(self, p, text, r):
        r.say.append(self.last_reply or "아직 드린 말씀이 없어요.")

    def _hush(self, p, text, r):
        r.end = True

    _empty = _wake_only = _hush

    def _version(self, p, text, r):
        r.say.append("서버로 도는 클로드예요.")

    def _recall(self, p, text, r):
        """'오늘 뭐 했어', '아까 뭐라 했지': 서버에 남은 오늘 대화를 붙여서 대답."""
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today = [(w, t) for w, t in convo_memory.recent(time.time() - start + 1, 80)]
        lines = [f"{'지훈' if w == 'user' else '클로드'}: {t}" for w, t in today][-60:]
        extra = ("\n\n오늘 나눈 대화 기록 (이걸 보고 짧게 정리해서 대답):\n" + "\n".join(lines)) if lines \
            else "\n\n오늘 서버에 남은 대화 기록이 없어요. 없다고 솔직히 말하세요."
        self._chat(p, text, r, extra=extra)

    def _chat_kind(self, text: str) -> str:
        """'대화'로 잡힌 말 중에 서버가 따로 챙길 것: 날씨 묻기, 일정 묻기."""
        import weather as weather_mod
        if self.weather and weather_mod.asks_weather(text):
            return "web_answer"
        if SCHEDULE.search(text):
            return "schedule"
        return "chat"

    def _schedule(self, p, text, r):
        """일정 묻기: 서버에는 아직 캘린더가 없어서, 맞춰 둔 알림을 같이 주고 AI 가 솔직히 대답."""
        items = self.reminders.upcoming() if self.reminders else []
        lines = [f"- {say_time(datetime.fromisoformat(i['due']))} {i['label']}" for i in items[:8]]
        note = ("\n\n맞춰 둔 알림:\n" + "\n".join(lines)) if lines else "\n\n맞춰 둔 알림: 없음"
        note += ("\n구글 캘린더는 아직 이 서버에 연결 전이라 볼 수 없다. 일정을 물으면 알림만 말하고, "
                 "캘린더는 아직 못 본다고 짧게 덧붙인다.")
        self._chat(p, text, r, extra=note)

    def _web_answer(self, p, text, r):
        """실시간 정보: 날씨는 서버가 바로, 나머지는 웹 검색 → 없으면 집 PC → 그것도 없으면 아는 만큼 솔직히."""
        import weather as weather_mod
        if self.weather and weather_mod.is_weather(text):
            try:
                r.say.append(self.weather(text))
                return
            except Exception as e:  # noqa: BLE001
                log.warning("날씨 실패: %s", type(e).__name__)
        if self.web and self.web() is not None:
            if self.ask_stream and self._on_part:
                self._chat(p, text, r)      # 웹 검색까지 되는 대답을 첫 문장부터 바로
                return
            try:
                ans = self.web()(self._system(), self._history() + [{"role": "user", "content": text}])
                if ans:
                    r.say.append(ans)
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("웹 검색 실패: %s", type(e).__name__)
        if self.pc_online():
            r.to_pc = text      # 집 PC 의 Claude 가 검색해서 대답
            return
        self._chat(p, text, r, extra="\n\n지금은 웹 검색을 못 해. 최신 정보가 필요한 질문이면 확실한 것만 말하고, "
                                     "모르면 지금은 실시간으로 찾아볼 수 없다고 짧게 말해.")

    _search = _web_answer

    def _history(self):
        return [{"role": "user" if who == "user" else "assistant", "content": t}
                for who, t in convo_memory.recent(3 * 3600, 16)]

    def _system(self, extra: str = "") -> str:
        memo = convo_memory.memo_note({})
        import talk_style
        return SYSTEM + talk_style.prompt_note().replace("사용자가", f"{USER}님이") + \
            (f"\n\n{USER}님이 기억해 달라고 한 것:\n{memo}" if memo else "") + \
            f"\n\n지금은 {_now_rounded()} 무렵 (한국 시간)." + extra

    def _chat(self, p, text, r, extra: str = ""):
        # 서버는 집 PC 보다 길게 기억: 최근 3시간 안의 대화 16마디까지 이어서
        msgs = self._history() + [{"role": "user", "content": text}]
        g = glossary_hint(text)
        shaky = self._shaky(text)
        system = self._system(extra + (f"\n\n이 말에 나온 줄임말·은어 뜻 (알아듣기만, 따라 쓰지 말 것): {g}" if g else "")
                              + (f"\n\n받아쓰기가 확실하지 않은 낱말: {', '.join(shaky)}. 앞뒤 대화로 뜻이 분명하면 그대로 대답하고, "
                                 "뜻이 갈리면 짐작해서 대답하지 말고 어느 쪽인지 한 문장으로 짧게 되묻는다." if shaky else ""))
        failed = False
        if self.ask_stream and self._on_part:
            try:
                if self._stream_answer(system, msgs, r):
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("AI 흘려 받기 실패: %s", type(e).__name__)
                if r.streamed:
                    return
        try:
            ans = (self.ask_ai(system, msgs) or "").strip()
        except Exception as e:  # noqa: BLE001
            log.warning("AI 실패: %s", type(e).__name__)
            ans, failed = "", True
        if not ans and not failed:
            ans = "대답 AI 키가 아직 서버에 없어요. 오른쪽 위 설정에서 키를 넣어 주시면 바로 대화할 수 있어요."
        r.say.append(ans or "지금은 대답 AI에 연결이 안 돼요. 잠시 뒤에 다시 말씀해 주세요.")

    def _stream_answer(self, system, msgs, r: Result) -> bool:
        """조각을 모아 문장이 끝날 때마다 on_part. 받은 게 있으면 True."""
        buf = ""
        gen = self.ask_stream(system, msgs)
        for piece in gen:
            if getattr(self, "_stop", None) is not None and self._stop.is_set():
                close = getattr(gen, "close", None)
                if close:
                    close()
                r.streamed.append("(끊김)")    # 대화 기록에 끊긴 걸 남김 (다음 말에서 이어 가게)
                return True
            buf += piece
            while True:
                m = _SENT_END.search(buf)
                if not m or m.end() < 8:
                    break
                sent, buf = buf[:m.end()].strip(), buf[m.end():]
                if sent:
                    r.streamed.append(sent)
                    self._on_part(sent)
        if buf.strip():
            r.streamed.append(buf.strip())
            self._on_part(buf.strip())
        return bool(r.streamed)

