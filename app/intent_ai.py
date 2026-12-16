"""정해진 문장 규칙이 못 알아들은 말을 AI 한 번 불러서 '할 일'로 바꿉니다 (도구 호출 방식).

흐름: 규칙(commands.parse)이 '대화'로 판정 -> 명령처럼 들리거나 '그거/아까/다시' 같은 말이 있으면
      여기서 AI(Gemini flash 먼저)에게 도구 목록을 주고 하나(또는 순서대로 몇 개)를 고르게 함.
      고른 도구는 기존 실행 코드(Intent)로 바꿔서 실행. 대화면 그냥 대화로.
- 2.5초 안에 답이 없으면 포기하고 대화로 넘어갑니다 (늦게 온 답은 버림).
- 보내기·결제·삭제처럼 되돌리기 어려운 일은 여기서 바로 하지 않습니다. 카톡·메일은 초안만,
  나머지는 원래 있던 말 확인 단계를 그대로 거칩니다.
- AI 가 고른 값은 그대로 믿지 않고, 아는 도구·허용된 값인지 검사한 뒤 씁니다.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

import fallback_ai as fb

log = logging.getLogger("intent_ai")

_IMPERATIVE = re.compile(
    r"(줘|줄래|줄 ?수 ?있어|주세요|주라|해|해라|하자|켜|꺼|틀어|닫아|열어|바꿔|보여|찾아|봐|가자|넘겨|올려|내려|"
    r"적어|써|읽어|띄워|돌려|멈춰|맞춰|키워|줄여|눌러|들어가|나가|저장|실행|재생|정지|종료|최소화|최대화|복사|붙여)"
    r"\s*(요|라|봐)?[.!?]*$")
_REFER = re.compile(r"(그거|그것|저거|이거|아까|방금|다시|또|한 번 더|한번 더|같은 거|그 영상|그 노래|그 창|그 사이트)")
_CHATTY = re.compile(r"(설명해|알려 ?줘|말해 ?줘|이야기해|얘기해|추천해|생각해|어떻게 생각|의견|요약해|번역해|써 ?줄래|지어 ?줘)")


def worth_trying(text: str) -> bool:
    """규칙이 '대화'로 본 말 중에 AI 로 할 일을 골라 볼 만한지 (아니면 바로 대화로 -> 빠름)."""
    t = text.strip()
    if not t or len(t) > 90:
        return False
    if _REFER.search(t):
        return True
    if _CHATTY.search(t) and not re.search(r"(켜고|열고|틀고|닫고)", t):
        return False
    return bool(_IMPERATIVE.search(t)) or bool(re.search(r"(켜고|열고|틀고|닫고|끄고)", t))


def _fn(name, desc, props=None, req=None):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": req or []}}}


_S = {"type": "string"}
TOOLS = [
    _fn("open_app", "PC 프로그램·게임 실행 (예: 메모장, 크롬, 롤, 마스터 듀얼)", {"name": _S}, ["name"]),
    _fn("open_site", "웹사이트 열기", {"name": _S}, ["name"]),
    _fn("close_app", "켜져 있는 프로그램이나 브라우저 속 사이트(유튜브 등) 닫기", {"name": _S}, ["name"]),
    _fn("find_file", "내 PC(바탕화면·문서·다운로드)에서 파일을 이름으로 찾아 열거나 위치 보여주기",
        {"words": {"type": "array", "items": _S, "description": "파일 이름에 들어갈 낱말"},
         "kind": {"type": "string", "enum": ["", "엑셀", "한글", "워드", "pdf", "피피티", "사진", "영상", "음악", "압축", "텍스트"]},
         "when": {"type": "string", "enum": ["", "오늘", "어제", "이번주", "지난주", "최근"]},
         "open": {"type": "boolean"}}, ["words"]),
    _fn("undo", "방금 한 일 되돌리기 (닫은 탭·창 다시 열기, 볼륨·창 크기 원래대로)", {}, []),
    _fn("switch_window", "이미 켜진 프로그램 창으로 전환", {"name": _S}, ["name"]),
    _fn("window", "지금 맨 앞 창 다루기", {"op": {"type": "string", "enum":
        ["min", "max", "close", "desktop", "fullscreen"]}}, ["op"]),
    _fn("youtube", "유튜브에서 찾기(play=false) 또는 바로 틀기(play=true)",
        {"query": _S, "play": {"type": "boolean"}}, ["query"]),
    _fn("web_answer", "날씨·시세·뉴스·경기 결과처럼 지금 바뀌는 사실을 검색해서 말로 대답", {"query": _S}, ["query"]),
    _fn("web_search", "브라우저에 검색 결과 띄우기", {"query": _S}, ["query"]),
    _fn("shop", "쇼핑몰에서 상품 찾기 (결제는 절대 안 함)", {"query": _S, "site": _S}, ["query"]),
    _fn("image", "사진 찾아서 화면에 띄우기", {"query": _S}, ["query"]),
    _fn("media", "재생 중인 음악·영상 조작", {"cmd": {"type": "string", "enum": ["play_pause", "next", "prev", "stop"]}},
        ["cmd"]),
    _fn("volume", "PC 볼륨", {"dir": {"type": "string", "enum": ["up", "down", "mute_on", "mute_off", "mute", "set"]},
                             "amount": {"type": "integer"}}, ["dir"]),
    _fn("reminder", "알림·타이머 맞추기. after_minutes 또는 at(24시간 HH:MM) 중 하나",
        {"after_minutes": {"type": "integer"}, "at": _S, "label": _S}),
    _fn("type_text", "지금 커서가 있는 곳에 글 입력", {"text": _S}, ["text"]),
    _fn("clipboard_read", "복사해 둔 글 읽어 주기"),
    _fn("open_settings", "윈도우 설정 화면 열기 (블루투스, 와이파이, 디스플레이, 소리 등)", {"page": _S}, ["page"]),
    _fn("open_folder", "폴더 열기 (다운로드, 문서, 사진, 바탕화면 등)", {"name": _S}, ["name"]),
    _fn("screenshot", "화면 캡처 도구 열기"),
    _fn("kakao_draft", "카톡 메시지 초안 쓰기 (보내기 전 꼭 확인받음)", {"to": _S, "message": _S}, ["to"]),
    _fn("mail_draft", "메일 초안 쓰기 (보내기는 사용자가 누름)", {"to": _S, "about": _S}, ["about"]),
    _fn("screen_question", "지금 화면에 보이는 것에 대해 답하기 (이거 뭐야, 이 에러 뭐야, 번역해 줘)",
        {"mode": {"type": "string", "enum": ["what", "translate", "summary"]}}),
    _fn("computer", "다른 도구로 안 되는 여러 단계 화면 조작을 마우스·키보드로 직접 하기. 사용자가 해 달라고 한 일일 때만",
        {"goal": _S}, ["goal"]),
    _fn("video", "유튜브 영상 조작: 앞뒤로 이동(seconds), 처음부터, 자막, 속도(speed 0.5~2)",
        {"action": {"type": "string", "enum": ["back", "forward", "restart", "captions", "faster", "slower", "speed"]},
         "seconds": {"type": "integer"}, "speed": {"type": "number"}}, ["action"]),
    _fn("page_key", "지금 보는 브라우저·프로그램에 단축키",
        {"action": {"type": "string", "enum": ["new_tab", "close_tab", "reopen_tab", "back", "forward", "refresh", "top",
                                               "bottom", "zoom_in", "zoom_out", "copy", "paste", "select_all", "find",
                                               "save", "undo_edit"]}}, ["action"]),
    _fn("screen", "화면 설정: 모니터 끄기, 어두운/밝은 모드, 밝기",
        {"action": {"type": "string", "enum": ["monitor_off", "dark", "light", "brighter", "darker"]}}, ["action"]),
    _fn("again", "방금 한 조작(볼륨·영상 이동·단축키)을 한 번 더", {}, []),
    _fn("clarify", "대상·값이 분명하지 않을 때 짧게 되묻기 (한 문장)", {"question": _S}, ["question"]),
    _fn("chat", "PC 조작이 아니라 질문·대화·설명·추천이면 이걸 고름"),
]
NAMES = {t["function"]["name"] for t in TOOLS}

SYSTEM = """너는 한국어 음성비서의 '할 일 고르기' 담당이야. 사용자의 말(받아쓰기라 오타가 있을 수 있음)을 보고 도구를 골라.
규칙:
- 보통은 도구 하나. '메모장 켜고 장보기 목록 적어줘'처럼 순서가 분명한 여러 일이면 순서대로 여러 개.
- '크롬 닫는 법 알려줘', '크롬 닫지 마'는 닫기 명령이 아니야. 방법·설명·의견·잡담은 chat.
- '그거/아까 그거/다시'는 아래 최근 한 일 목록에서 대상을 찾아 구체적인 값으로 채워. 후보가 여럿이거나 없으면 clarify.
- 대상이나 수치가 불분명하면 추측하지 말고 clarify (예: '누구한테 보낼까요?').
- computer 는 다른 도구로 안 될 때만. 결제·구매 확정·삭제·보내기를 직접 하지 마.
- 값은 사용자 말에 있는 단어를 그대로 써. 받아쓰기 오타는 아는 이름으로 고쳐도 돼.
- '방금 나눈 말'을 보고 이어지는 말로 해석해. 사용자가 고쳐 말하거나('말고', '~말이야', '~라니까') 답답해하면 바로 앞 요청을 다시 제대로 해.
- '앱·창·떠 있는·재생 중인 ~'처럼 이미 열린 걸 가리키면 새로 열거나 검색하지 말고 열려 있는 창 목록에서 골라 switch_window.
  '웹앱 창'은 크롬으로 설치한 앱이야 (예: '유튜브 (chrome 웹앱 창)' = 유튜브 앱).
- '클로드'는 너(비서)의 이름이야. 클로드라는 앱을 열지 마.
- 받아쓰기가 이상한 문장이면 낱말 몇 개(유튜브, 창, 앱, 위로 등)와 앞 대화로 뜻을 짐작해. 정말 모르겠으면 clarify.
- type_text 에 쓸 내용을 지어야 하면(예: 장보기 목록) 짧고 자연스럽게 지어.
예시:
- '메모장 켜고 장보기 목록 적어줘' -> open_app(메모장), type_text(우유, 계란, 두부 ...)
- '유튜브 좀 닫아봐' -> close_app(유튜브)
- '아까 그 노래 다시 틀어' (최근: youtube 아이유 밤편지) -> youtube(아이유 밤편지, play=true)
- '그 노래 틀어줘' (최근 기록 없음) -> clarify(어떤 노래를 틀까요?)
- '카톡 켜놓은 거 보여줘' -> switch_window(카톡)
- '블루투스 좀 켜줘' -> open_settings(블루투스)
- '내일 부산 비 와?' -> web_answer(내일 부산 날씨)
- '삼십 분 있다가 빨래 꺼내라고 해줘' -> reminder(after_minutes=30, label=빨래 꺼내기)
- '엄마한테 늦는다고 카톡해' -> kakao_draft(엄마, 오늘 좀 늦어요)
- '크롬 닫는 법 알려줘' -> chat
- '이거 꺼줘' (지금 맨 앞 창: 유튜브) -> close_app(유튜브)
- '방금 거 다시 열어' -> undo
- '지난번에 쓴 자기소개서 좀 띄워 봐' -> find_file(words=[자기소개서], open=true)
- '영상 한 20초만 뒤로 돌려봐' -> video(back, seconds=20)
- '이거 좀 빨리 틀어 한 1.5배로' -> video(speed, speed=1.5)
- '아까 그 페이지로 돌아가' -> page_key(back)
- '눈 아파 화면 좀 어둡게' -> screen(darker)
- '나 오늘 너무 피곤하다' -> chat
- '유튜브 앱 창 위로 올려줘' (열린 창: 유튜브 (chrome 웹앱 창), 카카오톡) -> switch_window(유튜브)
- '창 말고 유튜브 앱' (방금: 사용자가 유튜브 창을 올려 달라고 함) -> switch_window(유튜브)
- '지금 재생 중인 유튜브 말이야' -> switch_window(유튜브)
- '유희왕 유튜브 창 아래로 내려가 있는 거' (받아쓰기 오류, 열린 창에 유튜브) -> switch_window(유튜브)
- '디스코드 좀 앞으로' -> switch_window(디스코드)
- '유튜브 앱에서 님도 하셈 부거 나옴 틀어 줘' -> youtube(님도 하셈 부거 나옴, play=true)  (제목이 있으면 틀기. 유튜브 앱 창에서 저절로 열림)
- '나는 유튜브 앱에서 틀어 달라고 했는데 왜 크롬에서 틀어' (최근: youtube 님도 하셈 부거 나옴) -> youtube(님도 하셈 부거 나옴, play=true)
- '아니, 크롬 창은 닫고 유튜브 앱에서 틀어달라고' (최근: youtube 님도 하셈 부거 나옴) -> close_app(크롬), youtube(님도 하셈 부거 나옴, play=true)
- '저거 크롬은 꺼 줘' -> close_app(크롬)  (아니·저거·지금 같은 군말은 이름에서 빼)"""


def _recent_text(recent: list[dict]) -> str:
    lines = []
    for d in recent[-3:]:
        lines.append(f"- {d.get('kind')}: {d.get('title') or d.get('target') or ''} (말: {d.get('said', '')})")
    return "\n".join(lines) or "- 없음"


# Gemini 생각(reasoning)을 줄이는 값을 못 받는 모델이면 다음부터 안 보냄
_NO_EFFORT: set[str] = set()


def _user_msg(text: str, recent: list[dict], apps: list[str], active: str = "", windows: list[str] | None = None,
              turns: list[tuple[str, str]] | None = None, hint: str = "", alt: str = "") -> str:
    user = f"최근 한 일:\n{_recent_text(recent)}\n"
    if turns:
        user += "방금 나눈 말 (오래된 것부터):\n" + "\n".join(
            f"- {'사용자' if who == 'user' else '비서'}: {said[:80]}" for who, said in turns[-6:]) + "\n"
    if active:
        user += f"지금 맨 앞에 있는 창: {active[:120]}\n"
    if windows:
        user += "지금 열려 있는 창 (위에 있는 것부터): " + ", ".join(w[:40] for w in windows[:15]) + "\n"
    if hint:
        user += f"빠른 규칙의 추측 (틀릴 수 있음, 참고만): {hint[:120]}\n"
    if apps:
        user += "이 PC 에 등록된 프로그램: " + ", ".join(apps[:40]) + "\n"
    if alt and alt.replace(" ", "") != text.replace(" ", ""):
        user += f"같은 말을 다른 받아쓰기가 들은 모양 (발음이 뭉개졌을 수 있음, 둘을 같이 보고 뜻을 짐작): {alt[:120]}\n"
    try:
        from colloquial import glossary_hint
        g = glossary_hint(text)
    except Exception:  # noqa: BLE001
        g = ""
    if g:
        user += f"말 속 줄임말·은어 뜻 (알아듣기용): {g}\n"
    return user + f"\n사용자 말: {text}"


def _call(p: fb.Provider, text: str, recent: list[dict], apps: list[str], timeout: float,
          active: str = "", windows: list[str] | None = None, turns: list[tuple[str, str]] | None = None,
          hint: str = "", alt: str = "") -> dict:
    user = _user_msg(text, recent, apps, active, windows, turns, hint, alt)
    body = {"model": p.model, "max_tokens": 400, "temperature": 0,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "tools": TOOLS, "tool_choice": "auto"}
    if p.key == "gemini" and p.model not in _NO_EFFORT:
        body["reasoning_effort"] = "low"
    try:
        resp = fb._post(p, body, timeout)
    except fb.FallbackError as e:
        if "reasoning_effort" in body and " 400 " in f" {e} ":
            _NO_EFFORT.add(p.model)
            body.pop("reasoning_effort")
            resp = fb._post(p, body, timeout)
        else:
            raise
    with resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


# ---------------------------------------------------------------- Claude Pro (이 PC 의 Claude Code) 로 고르기
def _tool_lines() -> str:
    out = []
    for t in TOOLS:
        f = t["function"]
        props = f["parameters"]["properties"]
        args = []
        for k, v in props.items():
            if v.get("enum"):
                args.append(f"{k}: {'|'.join(x for x in v['enum'] if x) or '문자'}")
            else:
                args.append(f"{k}: {({'string': '문자', 'integer': '정수', 'number': '숫자', 'boolean': 'true/false', 'array': '문자 목록'}).get(v.get('type'), '값')}")
        out.append(f"- {f['name']}({', '.join(args)}): {f['description']}")
    return "\n".join(out)


CLAUDE_SYSTEM = (SYSTEM + "\n\n도구 목록:\n" + _tool_lines() + """

출력: JSON 한 줄만. 설명·``` 없이.
{"calls": [{"name": "도구 이름", "args": {...}}]}
대화면 {"calls": [{"name": "chat", "args": {}}]}""")


def claude_model(settings: dict) -> str:
    return str(settings.get("intent_claude_model") or "haiku")


def _claude_provider(settings: dict) -> fb.Provider | None:
    if settings.get("intent_brain", "claude") != "claude" or not fb.ready("claude_pro", settings):
        return None
    p = fb.get_provider("claude_pro", settings)
    return fb.Provider(p.key, p.label, p.base, p.env, claude_model(settings), p.kind)


def prewarm(settings: dict) -> None:
    """할 일 고르기용 Claude 를 미리 켜 둠."""
    p = _claude_provider(settings)
    if p:
        fb.prewarm(p, CLAUDE_SYSTEM, settings, stream=False, web=False)


def _parse_claude(text: str) -> list[tuple[str, dict]]:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise fb.FallbackError("Claude Pro: 고르기 대답 형식이 달라요")
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        raise fb.FallbackError("Claude Pro: 고르기 대답 JSON 이 깨짐") from None
    out = []
    for c in (obj.get("calls") or [])[:4]:
        if isinstance(c, dict) and c.get("name") in NAMES and isinstance(c.get("args") or {}, dict):
            out.append((c["name"], c.get("args") or {}))
    return out


def _call_claude(p: fb.Provider, user: str, timeout: float, settings: dict) -> list[tuple[str, dict]]:
    text = fb.cli_complete(p, CLAUDE_SYSTEM, user + "\n\nJSON 한 줄로만 답해.", settings,
                           timeout=timeout, web=False)
    return _parse_claude(text)


class _Speed:
    """Claude 로 고르는 데 걸린 시간 기록. 계속 너무 느리면 알아서 빠른 쪽(Gemini)을 먼저 씀."""

    def __init__(self):
        self.times: list[float] = []
        self.slow_until = 0.0

    def add(self, sec: float, budget: float) -> None:
        self.times = (self.times + [sec])[-5:]
        if len(self.times) >= 3 and sorted(self.times)[len(self.times) // 2] > budget:
            self.slow_until = time.time() + 1800
            log.warning("Claude 로 고르기가 계속 %.1f초 넘게 걸려서 30분 동안 Gemini 먼저 씀 (최근 %s)",
                        budget, [round(x, 1) for x in self.times])
            self.times = []

    def slow(self) -> bool:
        return time.time() < self.slow_until


SPEED = _Speed()


def _calls(obj: dict) -> list[tuple[str, dict]]:
    out = []
    try:
        msg = obj["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return out
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        name = fn.get("name")
        if name not in NAMES:
            continue
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        if isinstance(args, dict):
            out.append((name, args))
    return out[:4]


def ready(settings: dict) -> bool:
    """할 일 고르기에 쓸 AI 가 있는지 (이 PC 의 Claude Pro 또는 인터넷 API)."""
    try:
        return bool(_claude_provider(settings)) or any(p.kind == "http" for p in fb.order(settings))
    except Exception:  # noqa: BLE001
        return False


def ask_back(kind: str, p: dict) -> str | None:
    """AI 가 늦을 때 규칙의 추측으로 짧게 되묻는 말. 추측이 없으면 None."""
    name, q = str(p.get("name") or ""), str(p.get("query") or "")
    if kind == "switch_window" and name:
        return f"{name} 창을 앞으로 가져올까요?"
    if kind == "open_app" and name:
        return f"{name} 켤까요?"
    if kind == "close_app" and name:
        return f"{name} 닫을까요?"
    if kind == "youtube":
        return f"유튜브에서 {q} 틀어 볼까요?" if q else "유튜브 열까요?"
    if kind in ("search", "web_answer", "shop", "image") and q:
        return f"{q} 찾아 볼까요?"
    return None


def ask(text: str, settings: dict, recent: list[dict] | None = None, apps: list[str] | None = None,
        timeout: float | None = None, active: str = "", windows: list[str] | None = None,
        turns: list[tuple[str, str]] | None = None, hint: str = "", alt: str = "") -> list[tuple[str, dict]] | None:
    """고른 도구들 [(이름, 값)]. 못 고르면 None (-> 대화로)."""
    budget = float(timeout if timeout is not None else settings.get("intent_ai_sec", 2.5))
    provs = [p for p in fb.order(settings) if p.kind == "http"]
    cp = _claude_provider(settings)
    # Claude 가 요즘 계속 느리면 다른 AI 답이 먼저 오는 대로 씀 (Claude 도 같이 물어봄: 다른 AI 가 안 될 때 대비)
    prefer_http = bool(cp and SPEED.slow() and provs)
    if not provs and not cp:
        return None
    # Claude 와 다른 AI 를 같이 물어보고 먼저 온 좋은 답을 씀 (예전엔 Claude 가 늦으면 버리고
    # 다른 AI 도 안 물어봐서 "잘 못 알아들었어요"가 자주 나왔음).
    hard = budget + float(settings.get("intent_ai_extra_sec", 3.5))   # 늦어도 이만큼은 기다림
    t0 = time.time()
    got: dict = {}
    done = threading.Event()
    lock = threading.Lock()
    running = [0]

    def finish(key, calls, by):
        with lock:
            got.setdefault(key, (calls, by))
        done.set()

    def run_claude():
        t1 = time.time()
        try:
            user = _user_msg(text, recent or [], apps or [], active, windows, turns, hint, alt)
            calls = _call_claude(cp, user, max(hard + 2.0, 8.0), settings)
            SPEED.add(time.time() - t1, budget)
            finish("claude", calls, "Claude Pro")
        except Exception as e:  # noqa: BLE001
            log.warning("할 일 고르기 실패(Claude Pro): %s", e)
        finally:
            with lock:
                running[0] -= 1
            done.set()

    def run_http():
        try:
            for p in provs[:2]:
                left = t0 + hard - time.time()
                if left < 0.4:
                    return
                try:
                    obj = _call(p, text, recent or [], apps or [], left, active, windows, turns, hint, alt)
                    finish("http", _calls(obj), p.label)
                    return
                except Exception as e:  # noqa: BLE001
                    log.warning("할 일 고르기 실패(%s): %s", p.label, e)
        finally:
            with lock:
                running[0] -= 1
            done.set()

    workers = ([run_claude] if cp else []) + ([run_http] if provs else [])
    running[0] = len(workers)
    for w in workers:
        threading.Thread(target=w, daemon=True).start()
    result: dict = {}
    while True:
        now = time.time()
        with lock:
            alive = running[0]
            if "claude" in got:                               # Claude 가 오면 바로
                result["calls"], result["by"] = got["claude"]
            elif "http" in got and (not cp or prefer_http or now - t0 >= budget or alive == 0):
                result["calls"], result["by"] = got["http"]   # Claude 가 늦거나 실패하면 다른 AI 답
        if result or alive == 0 or now - t0 >= hard:
            break
        done.wait(0.05)
        done.clear()
    if "calls" not in result:
        log.info("할 일 고르기 시간 초과/실패 (%.1f초)", time.time() - t0)
        return None
    log.info("할 일 고르기 %.2f초 (%s): %r -> %s", time.time() - t0, result.get("by"), text, result["calls"])
    return result["calls"] or [("chat", {})]


# ---------------------------------------------------------------- 도구 -> 기존 실행 단위로
def _s(v, n=200) -> str:
    return str(v or "").strip()[:n]


def to_intents(calls: list[tuple[str, dict]], text: str):
    """[(kind, params)] 로 바꿈. clarify 는 ("clarify", {"question"}), chat 은 빈 목록이 아니라 None 신호."""
    import winctl
    from actions import site_url
    out = []
    for name, a in calls:
        if name == "chat":
            return None
        if name == "find_file":
            words = [_s(w, 40) for w in (a.get("words") or []) if _s(w, 40)][:4]
            kind = _s(a.get("kind"), 10)
            when = _s(a.get("when"), 10)
            if words or kind:
                out.append(("find_file", {"words": words, "kind": kind if kind in winctl.FILE_KINDS else "",
                                          "when": when, "act": "open" if a.get("open") else "find"}))
            continue
        if name == "undo":
            out.append(("undo", {}))
            continue
        if name == "again":
            out.append(("again", {}))
            continue
        if name == "video":
            act = a.get("action")
            try:
                sec = max(5, min(300, int(a.get("seconds") or 10)))
            except (TypeError, ValueError):
                sec = 10
            if act in ("back", "forward"):
                n = max(1, round(sec / 10))
                out.append(("yt_key", {"keys": ["j" if act == "back" else "l"], "times": n,
                                       "say": f"{n * 10}초 {'뒤로' if act == 'back' else '앞으로'} 갔어요."}))
            elif act == "restart":
                out.append(("yt_key", {"keys": ["0"], "times": 1, "say": "처음부터 틀었어요."}))
            elif act == "captions":
                out.append(("yt_key", {"keys": ["c"], "times": 1, "say": "자막을 바꿨어요."}))
            elif act in ("faster", "slower"):
                out.append(("yt_key", {"keys": ["shift", "." if act == "faster" else ","], "times": 1,
                                       "say": "조금 빠르게 했어요." if act == "faster" else "조금 느리게 했어요."}))
            elif act == "speed":
                steps = {0.5: 1, 0.75: 2, 1.0: 3, 1.25: 4, 1.5: 5, 1.75: 6, 2.0: 7}
                try:
                    v = min(steps, key=lambda x: abs(x - float(a.get("speed") or 1)))
                except (TypeError, ValueError):
                    v = 1.0
                out.append(("yt_speed", {"steps": steps[v], "say": f"{v:g}배속으로 했어요." if v != 1 else "보통 속도로 했어요."}))
            continue
        if name == "page_key":
            keys = {"new_tab": (["ctrl", "t"], "새 탭을 열었어요."), "close_tab": (["ctrl", "w"], "탭을 닫았어요."),
                    "reopen_tab": (["ctrl", "shift", "t"], "닫은 탭을 다시 열었어요."),
                    "back": (["alt", "left"], "이전 페이지로 갔어요."), "forward": (["alt", "right"], "다음 페이지로 갔어요."),
                    "refresh": (["f5"], "새로 고쳤어요."), "top": (["home"], "맨 위로 갔어요."),
                    "bottom": (["end"], "맨 아래로 갔어요."), "zoom_in": (["ctrl", "="], "크게 했어요."),
                    "zoom_out": (["ctrl", "-"], "작게 했어요."), "copy": (["ctrl", "c"], "복사했어요."),
                    "paste": (["ctrl", "v"], "붙여 넣었어요."), "select_all": (["ctrl", "a"], "전부 선택했어요."),
                    "find": (["ctrl", "f"], "찾기 창을 열었어요."), "save": (["ctrl", "s"], "저장했어요."),
                    "undo_edit": (["ctrl", "z"], "실행 취소했어요.")}.get(a.get("action"))
            if keys:
                out.append(("hotkey", {"keys": keys[0], "say": keys[1]}))
            continue
        if name == "screen":
            act = a.get("action")
            if act == "monitor_off":
                out.append(("monitor_off", {}))
            elif act in ("dark", "light"):
                out.append(("dark_mode", {"on": act == "dark"}))
            elif act in ("brighter", "darker"):
                out.append(("brightness", {"dir": "up" if act == "brighter" else "down"}))
            continue
        if name == "clarify":
            q = _s(a.get("question"), 120)
            return [("clarify", {"question": q})] if q else None
        if name == "open_app" and _s(a.get("name")):
            out.append(("open_app", {"name": _s(a["name"], 60)}))
        elif name == "open_site" and _s(a.get("name")):
            nm = _s(a["name"], 60)
            url = site_url(nm)
            out.append(("open_site", {"name": nm, "url": url}) if url else ("search", {"query": nm, "engine": "google"}))
        elif name == "close_app" and _s(a.get("name")):
            from pc_commands import _clean_name
            nm = re.sub(r"\s*\(.*?\)\s*", " ", _s(a["name"], 60)).strip()
            out.append(("close_app", {"name": _clean_name(nm) or nm or _s(a["name"], 60)}))
        elif name == "switch_window" and _s(a.get("name")):
            # '유튜브 (chrome 웹앱 창)' 처럼 목록 설명까지 붙여 오면 이름만
            nm = re.sub(r"\s*\(.*?\)\s*", " ", _s(a["name"], 60)).strip() or _s(a["name"], 60)
            out.append(("switch_window", {"name": nm}))
        elif name == "window" and a.get("op") in ("min", "max", "close", "desktop", "fullscreen"):
            out.append(("window", {"op": a["op"]}))
        elif name == "youtube" and _s(a.get("query")):
            out.append(("youtube", {"query": _s(a["query"], 100), "play": bool(a.get("play"))}))
        elif name == "web_answer" and _s(a.get("query")):
            out.append(("web_answer", {"query": _s(a["query"], 120)}))
        elif name == "web_search" and _s(a.get("query")):
            out.append(("search", {"query": _s(a["query"], 120), "engine": "google"}))
        elif name == "shop" and _s(a.get("query")):
            site = _s(a.get("site"), 20)
            out.append(("shop", {"query": _s(a["query"], 80),
                                 "engine": site if site in ("쿠팡", "네이버 쇼핑", "지마켓", "11번가") else ""}))
        elif name == "image" and _s(a.get("query")):
            out.append(("image", {"query": _s(a["query"], 60), "ask": False}))
        elif name == "media" and a.get("cmd") in ("play_pause", "next", "prev", "stop"):
            out.append(("media", {"cmd": a["cmd"]}))
        elif name == "volume" and a.get("dir") in ("up", "down", "mute_on", "mute_off", "mute", "set"):
            try:
                amt = int(a.get("amount") or (50 if a["dir"] == "set" else 10))
            except (TypeError, ValueError):
                amt = 10
            out.append(("volume", {"dir": a["dir"], "amount": max(0, min(100, amt))}))
        elif name == "reminder":
            label = _s(a.get("label"), 40)
            phrase = ""
            try:
                if a.get("after_minutes"):
                    phrase = f"{int(a['after_minutes'])}분 뒤에 {label} 알려줘"
            except (TypeError, ValueError):
                phrase = ""
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", _s(a.get("at"), 5))
            if not phrase and m:
                h, mi = int(m.group(1)), int(m.group(2))
                phrase = f"{h}시 {mi}분에 {label} 알려줘" if mi else f"{h}시에 {label} 알려줘"
            out.append(("rephrase", {"text": phrase}) if phrase else ("reminder_ask", {"request": text}))
        elif name == "type_text" and _s(a.get("text"), 2000):
            out.append(("type_text", {"text": _s(a["text"], 2000)}))
        elif name == "clipboard_read":
            out.append(("clipboard_read", {}))
        elif name == "open_settings":
            uri = winctl.settings_page(_s(a.get("page"), 30))
            out.append(("open_settings", {"name": _s(a.get("page"), 30), "uri": uri or "ms-settings:"}))
        elif name == "open_folder" and _s(a.get("name")) in winctl.FOLDERS:
            out.append(("open_folder", {"name": _s(a["name"])}))
        elif name == "screenshot":
            out.append(("hotkey", {"keys": ["win", "shift", "s"], "say": "캡처 도구를 열었어요"}))
        elif name == "kakao_draft" and _s(a.get("to")):
            out.append(("kakao", {"to": _s(a["to"], 30), "topic": _s(a.get("message"), 300)}))
        elif name == "mail_draft":
            out.append(("mail", {"to": _s(a.get("to"), 60) or None, "topic": _s(a.get("about"), 300)}))
        elif name == "screen_question":
            out.append(("screen_ask", {"mode": a.get("mode") if a.get("mode") in ("what", "translate", "summary")
                                       else "what", "lang": ""}))
        elif name == "computer" and _s(a.get("goal")):
            out.append(("computer", {"goal": _s(a["goal"], 300)}))
    return out or None


def is_order(text: str) -> bool:
    """분명히 무언가를 해 달라는 말 (AI 가 늦을 때 말로 때우지 않고 되묻기 위함)."""
    t = (text or "").strip(" .!?")
    return bool(re.search(r"(켜|꺼|닫아|열어|틀어|찾아|보내|써|적어|바꿔|줄여|키워|띄워|재생해|실행해)\s*(줘|줄래|주세요|봐|라)?$", t)) \
        and not re.search(r"(어떻게|방법|왜|뭐야|할까|알려)", t)
