"""창·설정·클립보드·입력 같은 PC 조작 말 알아듣기 (규칙). commands.parse 가 앞쪽에서 부릅니다.

돌려주는 값: (kind, params) 또는 None.
"""
from __future__ import annotations

import re

_TAIL = r"\s*(좀\s*)?(줘|줄래|줄래요|주세요|봐|라|요)?\s*$"
_NOT_APP = {"소리", "볼륨", "음량", "사운드", "알림", "알람", "타이머", "사진", "이미지", "그림", "미리보기", "노래", "음악",
            "영상", "동영상", "컴퓨터", "컴", "피씨", "pc", "피시", "전원", "시스템", "불", "마이크", "대답", "말",
            "녹음", "예약", "카톡 알림", "알림 읽어 주기", "알림 읽기", "카톡 읽어 주기", "이거", "그거", "저거",
            "창", "이 창", "지금 창", "현재 창", "이창", "화면", "전체 화면", "자막", "기록", "기억"}

# 창 조작
_WIN = [
    (r"^(이|지금|현재|맨 앞|앞에 있는)?\s*창\s*(좀\s*)?(닫아|꺼|없애)" + _TAIL, "close"),
    (r"^(이거|얘|이|지금|현재)?\s*(창)?\s*(좀\s*)?(최소화|내려\s*놔|작게\s*내려)\s*(해|시켜)?" + _TAIL, "min"),
    (r"^(이거|얘|이|지금|현재)?\s*(창)?\s*(좀\s*)?(최대화|크게\s*키워|꽉\s*채워)\s*(해|시켜)?" + _TAIL, "max"),
    (r"^(바탕\s*화면|바탕화면|데스크톱|데스크탑)\s*(으로|로)?\s*(좀\s*)?(보여|띄워|봐|가|로\s*가)?" + _TAIL, "desktop"),
    (r"^(창|화면|창들?)\s*(을\s*|를\s*)?(다|전부|모두|싹)\s*(내려|최소화|숨겨|치워)" + _TAIL, "desktop"),
    (r"^(전체\s*화면|풀\s*스크린|풀스크린|큰\s*화면)\s*(으로|로)?\s*(해|바꿔|봐|보자|키워|만들어)?" + _TAIL, "fullscreen"),
    (r"^(전체\s*화면|풀\s*스크린|풀스크린)\s*(끝|나가|빠져|해제|그만)", "fullscreen_off"),
]


_LEAD_FILL = re.compile(r"^(아니|아니요|아니야|아냐|그게 아니라|아|어|음|야|에이|그|저|이|저거|그거|이거|저기|지금|현재|일단|그냥|"
                        r"좀|빨리|얼른|켜져 ?있는|열려 ?있는|아까 켠|방금 켠)\s+")


def _clean_name(s: str) -> str:
    s = s.strip(" ,.!?")
    # '에이에스 지금 핑거 저거 크롬' -> 가리키는 말(저거·그거·이거) 뒤가 대상
    m = list(re.finditer(r"(?:^|\s)(저거|그거|이거|저 거|그 거)\s+", s))
    if m:
        s = s[m[-1].end():]
    prev = None
    while prev != s:
        prev = s
        s = _LEAD_FILL.sub("", s.strip(" ,.!?"))
    s = re.sub(r"\s*(창|앱|어플|프로그램|게임|사이트|탭)$", "", s.strip())
    s = re.sub(r"\s*(을|를|은|는|이|가|좀|도)$", "", s.strip())
    s = re.sub(r"\s*(창|앱|어플|프로그램|게임|사이트|탭)$", "", s.strip())
    return s.strip()


def is_undo(t: str) -> bool:
    """방금 한 일 되돌리기 ('방금 거 취소', '되돌려 줘', '방금 거 다시 열어 줘')."""
    return bool(re.fullmatch(r"(방금|아까|조금 전)?\s*(그거|그것|한 거|한 것|닫은 거|끈 거|거|것|볼륨|소리|창|탭)?\s*(좀\s*)?"
                             r"(취소|되돌려|되돌리|원래대로|실행\s*취소|다시\s*열어|복구)\s*(해|시켜|돌려|놔)?" + _TAIL, t))


def parse_pc(t: str, raw: str):
    if is_undo(t):
        return "undo", {"ctrlz": "실행" in t}
    # 방금 한 걸 한 번 더 ('한 번 더', '또', '더')
    if re.fullmatch(r"(같은\s*(거|걸|것)|그거|똑같이|방금\s*(거|것)|아까\s*(거|것))\s*(로\s*)?(을\s*|를\s*)?(한\s*번\s*더|다시|또)\s*(해|틀어|눌러)?" + _TAIL, t):
        return "again", {}
    if re.fullmatch(r"(한\s*번\s*더|다시\s*한\s*번|한\s*번\s*만\s*더|또|더|조금\s*더|좀\s*더|다시\s*해|또\s*해|한\s*번\s*더\s*해)\s*(해|눌러)?" + _TAIL, t):
        return "again", {}
    # '조금만 더 크게', '더 줄여' — 방금 다룬 것(볼륨·화면 크기·밝기·영상 속도)에 맞춰서
    m = re.fullmatch(r"(조금|좀|약간|살짝|훨씬)?\s*(만)?\s*더\s*(크게|키워|올려|높여|작게|줄여|내려|낮춰|밝게|어둡게|빠르게|느리게|빨리)\s*(해|돌려|틀어)?" + _TAIL, t)
    if m:
        return "more", {"dir": "up" if m.group(3) in ("크게", "키워", "올려", "높여", "밝게", "빠르게", "빨리") else "down",
                        "word": m.group(3)}
    # 창을 화면 반쪽으로 ('오른쪽으로 붙여', '왼쪽 반으로')
    m = re.fullmatch(r"(이\s*창|이거|창|얘)?\s*(을\s*|를\s*)?(좀\s*)?(화면\s*)?(왼쪽|오른쪽|왼편|오른편)\s*(으로|에)?\s*(반|절반|반쪽)?\s*(으로|에)?\s*(붙여|보내|옮겨|놔|둬|해|정렬해)?" + _TAIL, t)
    if m and (m.group(7) or m.group(9)):
        return "window", {"op": "snap_left" if m.group(5).startswith("왼") else "snap_right"}
    # 소리 조금 더 ('좀 더 크게', '더 줄여', '음소거 풀어')
    if re.fullmatch(r"(소리|볼륨)?\s*(좀\s*)?(조금\s*)?더\s*(크게|키워|올려)\s*(해|틀어)?" + _TAIL, t):
        return "volume", {"dir": "up", "amount": 10}
    if re.fullmatch(r"(소리|볼륨)?\s*(좀\s*)?(조금\s*)?더\s*(작게|줄여|낮춰|내려)\s*(해|틀어)?" + _TAIL, t):
        return "volume", {"dir": "down", "amount": 10}
    if re.fullmatch(r"(음소거|뮤트)\s*(좀\s*)?(풀어|해제|꺼|끝)\s*(해)?" + _TAIL, t):
        return "volume", {"dir": "mute_off"}
    # 'X 노래 틀어줘' -> 유튜브에서 바로 재생 ('노래 틀어줘'처럼 무엇인지 없으면 AI 가 앞말을 보고 고름)
    m = re.fullmatch(r"(.+?)\s*(의\s*)?(노래|음악|곡|플리|플레이리스트|뮤비|뮤직비디오)\s*(좀\s*)?(하나\s*)?(틀어|재생해|재생|들려)" + _TAIL, t)
    if m and not re.search(r"(에서|으로|로)(\s|$)", m.group(1)) and not re.fullmatch(r"(그|저|이|아까|아까 그|방금|그런|아무|아무거나|다른|다음|이전|그 다음)", m.group(1).strip()):
        who = re.sub(r"^(유튜브|유투브|youtube)\s*(앱|어플)?\s*", "", m.group(1).strip()).strip()
        return "youtube", {"query": f"{who} {m.group(3)}".strip(), "play": True}
    # 방금 한 말 다시
    if re.fullmatch(r"방금\s*(뭐라고|뭐라구|뭐라\s*했어|뭐라고\s*했어|뭐라고\s*했지|뭐라고\s*하셨어|한\s*말\s*다시)\s*(요)?", t):
        return "repeat", {}
    if re.fullmatch(r"(뭐라고|뭐라고요|뭐라구|네\?|응\?|다시\s*말해|다시\s*말해\s*줘|다시\s*한\s*번\s*말해\s*줘?|못\s*들었어|잘\s*못\s*들었어)\s*(요)?", t) or \
            re.fullmatch(r"(다시|한\s*번\s*더|한\s*번만\s*더|다시\s*한\s*번만?)\s*(말해|얘기해|이야기해|읽어|들려)\s*(줘|줄래|줄래요|주세요|봐)?", t):
        return "repeat", {}
    # 유튜브 광고 건너뛰기 = 화면의 '건너뛰기' 버튼 누르기
    if re.fullmatch(r"(광고\s*)?(스킵|건너뛰기|건너\s*뛰어|넘겨)\s*(해|눌러)?\s*(줘|줄래)?|광고\s*(좀\s*)?(넘겨|스킵해|건너뛰어)\s*(줘|줄래)?", t) \
            and not re.fullmatch(r"넘겨\s*(줘|줄래)?", t):
        return "click_text", {"name": "건너뛰기", "risky": False, "hands_off": False}
    # 지금 나오는 노래·영상 제목
    if re.fullmatch(r"(이|지금|지금 나오는|지금 틀어진|이거|방금 나온)\s*(노래|곡|음악|영상|거)\s*(제목\s*)?(이\s*|가\s*)?(뭐야|뭐지|뭐예요|뭐에요|알려\s*줘?|누구\s*노래야?)", t):
        return "now_playing", {}
    if re.fullmatch(r"(지금\s*)?(뭐|무슨\s*(노래|영상|곡))\s*(가\s*|이\s*)?(틀어져|나오고|나와|재생\s*중이야|재생되고)\s*(있어|있지|있니|있어요)?\s*\??", t):
        return "now_playing", {}
    # 고마워·잘했어 (AI 를 기다리지 않고 바로)
    if re.fullmatch(r"(고마워|고맙다|고마워요|고맙습니다|감사합니다|감사해|땡큐|thank you|잘했어|잘했다|잘했어요|최고야?|수고했어)\s*(요)?\s*(클로드)?", t):
        return "thanks", {}
    fq = _file_query(t)
    if fq:
        return "find_file", fq
    v = parse_video(t)
    if v:
        return v
    k = parse_keys(t)
    if k:
        return k
    c = parse_click(t)
    if c:
        return c
    # 지금 보고 있는 것 닫기 ('이거 꺼 줘', '지금 보는 거 닫아')
    if re.fullmatch(r"(이거|이것|얘|지금\s*(보는|켜진|켜져\s*있는|열린|열려\s*있는|틀어\s*놓은)\s*(거|것|창|탭)|이\s*탭|앞에\s*있는\s*(거|창))"
                    r"\s*(좀\s*)?(닫아|꺼|종료\s*해|종료)\s*(버려)?" + _TAIL, t):
        return "window", {"op": "close"}
    # 휴지통 비우기 (되돌릴 수 없어서 말로 확인받음)
    if re.search(r"휴지통\s*(을\s*|를\s*)?(좀\s*)?(비워|비우|정리|청소)", t):
        return "recycle_empty", {}

    # 화면 끄기, 어두운 모드, 밝기, 와이파이·블루투스
    if re.fullmatch(r"(모니터|화면|디스플레이)\s*(좀\s*)?(꺼|끄기|꺼\s*놔|꺼\s*둬)" + _TAIL, t):
        return "monitor_off", {}
    m = re.fullmatch(r"(다크\s*모드|어두운\s*모드|라이트\s*모드|밝은\s*모드|화이트\s*모드)\s*(로|으로)?\s*(좀\s*)?(켜|꺼|바꿔|해|변경해|전환해)?" + _TAIL, t)
    if m and (m.group(4) or m.group(2)):
        dark = bool(re.match(r"(다크|어두운)", m.group(1)))
        if m.group(4) == "꺼":
            dark = not dark
        return "dark_mode", {"on": dark}
    m = re.fullmatch(r"(화면\s*|모니터\s*)?밝기\s*(를\s*|좀\s*)*(올려|높여|밝게|키워|내려|낮춰|어둡게|줄여|(\d+)\s*(으로|로)?\s*(해|맞춰)?)" + _TAIL, t) or \
        re.fullmatch(r"화면\s*(좀\s*)?(더\s*)?(밝게|어둡게)\s*(해)?" + _TAIL, t)
    m2 = re.fullmatch(r"(화면\s*|모니터\s*)?밝기\s*(를\s*)?(제일|가장|완전)?\s*(최대|최고|최소|최저|제일\s*밝게|제일\s*어둡게|끝까지\s*(올려|내려))\s*(로|으로)?\s*(해|맞춰|올려|내려)?" + _TAIL, t)
    if m2:   # '밝기 최대로', '밝기 제일 어둡게'
        return "brightness", {"value": 100 if re.search(r"(최대|최고|밝게|올려)", t) else 10}
    if m:
        num = re.search(r"\d+", t)
        if num:
            return "brightness", {"value": int(num.group())}
        return "brightness", {"dir": "up" if re.search(r"(올려|높여|밝게|키워)", t) else "down"}
    m = re.fullmatch(r"(와이\s*파이|wifi|블루투스|야간\s*모드|비행기\s*모드|방해\s*금지)\s*(좀\s*)?(켜|꺼|연결해|끊어)" + _TAIL, t)
    if m:
        import winctl
        word = m.group(1).replace(" ", "") if "와이" in m.group(1) else m.group(1)
        word = {"와이파이": "와이파이", "wifi": "와이파이"}.get(word, word)
        uri = winctl.settings_page(word) or ("ms-settings:network-airplanemode" if "비행기" in word else "ms-settings:")
        return "open_settings", {"name": word, "uri": uri, "toggle": m.group(3)}

    # 윈도우 설정 화면
    m = re.search(r"^(.+?)\s*설정\s*(창|화면|페이지)?\s*(좀\s*)?(열어|켜|들어가|보여|띄워|가|바꾸|바꿔)", t) or \
        re.fullmatch(r"(.+?)\s*설정\s*(창|화면)?\s*(좀)?", t)
    if m:
        import winctl
        word = re.sub(r"\s*(의|에서|쪽)$", "", m.group(1).strip())
        uri = winctl.settings_page(word)
        if uri:
            return "open_settings", {"name": word, "uri": uri}

    # 폴더 열기 ('다운로드 폴더 열어줘'), 방금 받은 파일 열기
    m = re.search(r"^(내\s*)?(다운로드|다운|문서|내 문서|사진|그림|동영상|비디오|음악|바탕\s*화면|바탕화면)\s*폴더\s*(좀\s*)?(열어|켜|보여|띄워)", t)
    if m:
        return "open_folder", {"name": m.group(2)}
    if re.search(r"(방금|아까|최근에?|마지막에?|제일 최근에?)\s*(다운\s*받은|다운로드\s*한|다운로드된|받은)\s*(거|것|파일)\s*(좀\s*)?(열어|켜|보여|실행)", t):
        return "open_recent_download", {}

    # 클립보드 읽기
    if re.search(r"(복사한|복사해 둔|복사해둔|클립보드|붙여 넣을|붙여넣을)\s*(거|것|내용|글|문장)?\s*(에\s*)?(뭐|좀\s*)?(읽어|말해|들려|알려|뭐야|있어)", t):
        return "clipboard_read", {}
    if re.search(r"(복사한|클립보드)\s*(거|것|내용|글)?\s*(요약|번역|설명)", t):
        return "clipboard_ask", {"request": raw}

    # '○○ 라고 써줘/입력해줘' (지금 커서 있는 곳에 입력)
    m = re.search(r"^(.+?)\s*(?:이?라고|이라 ?고)\s*(?:좀\s*)?(?:써|적어|입력해|입력|타이핑해|쳐)\s*(?:줘|줄래|주세요|봐)?\s*$",
                  raw.strip(" .!?"))
    if m and not re.search(r"(카톡|메일|문자|메시지|한테|에게|께)", m.group(1)):
        body = m.group(1).strip().strip("'\"“”‘’")
        if body:
            return "type_text", {"text": body}

    # 창 조작
    for pat, op in _WIN:
        if re.search(pat, t):
            return "window", {"op": op}

    # 떠 있는 창을 앞으로 ('유튜브 앱 창 위로 올려줘', '카톡 앞으로 가져와', '디스코드 창 띄워줘')
    m = re.search(r"^(.+?)\s*((?:앱|어플|프로그램)?\s*창?)\s*(?:을|를)?\s*(?:좀\s*)?(?:다시\s*)?"
                  r"((?:화면\s*)?(?:맨\s*|제일\s*|가장\s*)?(?:위|앞)(?:으로|로|에)?)?\s*(?:좀\s*)?"
                  r"(올려|띄워|가져와|가져 와|가지고 와|불러와|불러 와|꺼내|보여)" + _TAIL, t)
    if m:
        name = _clean_name(m.group(1))
        marker = bool(m.group(2).strip() or m.group(3))
        verb = m.group(4)
        need_marker = verb in ("올려", "보여", "띄워")
        if (name and name not in _NOT_APP and (marker or not need_marker)
                and not re.search(r"(소리|볼륨|음량|밝기|목소리|노치|팝업|사진|이미지|그림|글자|자막|메모|목록|결과|날씨|뉴스|파일|폴더|다운|노래|영상|음악)", name)):
            return "switch_window", {"name": name, "front": True}

    # 창 바꾸기 ('카톡 창으로 바꿔줘', '디스코드로 넘어가줘', '크롬 띄워줘'는 여는 거라 제외)
    m = re.search(r"^(.+?)\s*(?:창)?\s*(?:으로|로)\s*(?:좀\s*)?(?:바꿔|넘어가|넘어 가|전환|이동|돌아가|돌아 가|가\s*줘|가자|가)" + _TAIL, t)
    if m:
        name = _clean_name(m.group(1))
        if name and name not in _NOT_APP and not re.search(r"(소리|볼륨|목소리|노치|팝업|원래|한국어|영어|다크|라이트|곡|노래|영상|화면|버전|모드|설정|페이지|탭|채널|처음|위|아래|앞|뒤|다음|이전|알람|알림|타이머)", name):
            return "switch_window", {"name": name}

    # 닫기/끄기 ('유튜브 좀 꺼줘', '크롬 닫아', '롤 종료해')
    m = re.search(r"^(.+?)\s*(?:좀\s*)?(?:꺼|끄고|닫아|닫고|종료해|종료|끝내|나가)\s*(?:줘|줄래|주세요|봐|라)?\s*$", t)
    if m:
        target, delay = m.group(1), 0
        md = re.search(r"\s*(\d+)\s*(분|시간)\s*(뒤|후|있다가|지나서|지나면)\s*(에|에는)?\s*$", target)
        if md:
            delay = int(md.group(1)) * (3600 if md.group(2) == "시간" else 60)
            target = target[: md.start()]
        name = _clean_name(target)
        if delay and name and len(name) <= 20 and not re.search(r"(컴퓨터|피씨|pc|전원)", name):
            return "close_app", {"name": name, "delay": delay}
        if name and name not in _NOT_APP and not re.search(
                r"(소리|볼륨|음량|알림|알람|타이머|사진|이미지|컴퓨터|피씨|pc|전원|마이크|화면 공유|자막|불|와이파이|블루투스|예약|기록)", name) \
                and len(name) <= 20:
            return "close_app", {"name": name}

    # 볼륨 말 바꿔 하기
    if re.search(r"^(너무\s*)?(시끄러|시끄럽|귀 아파|소리 커)", t) or re.search(r"너무 (커|시끄러)", t):
        return "volume", {"dir": "down", "amount": 20}
    if re.search(r"^(너무\s*)?(안 ?들려|작아서 안 ?들려|소리가? 작아)", t):
        return "volume", {"dir": "up", "amount": 20}
    return None


# 내 PC 파일 찾기 ('어제 받은 엑셀 파일 찾아줘', '견적서 파일 열어줘', '이력서 pdf 열어')
_KIND_WORDS = "엑셀|한글|워드|피디에프|pdf|피피티|파워포인트|ppt|사진|이미지|영상|동영상|음악|압축|텍스트|메모"
_KIND_ALONE = "엑셀|피디에프|pdf|피피티|파워포인트|ppt|워드"
_FILE_FILLER = {"받은", "만든", "저장한", "다운받은", "다운로드한", "쓴", "작성한", "내", "그", "그거", "거", "것", "좀",
                "저번에", "전에", "그때", "아까", "방금", "최근", "최근에", "이름", "이름이", "들어간", "있는", "제", "나"}


def _file_query(t: str):
    m = re.search(r"^(?P<what>.*?)\s*(?P<kind>" + _KIND_WORDS + r")?\s*(파일|문서)\s*(을\s*|를\s*)?(좀\s*)?"
                  r"(?P<act>찾아|열어|어디|켜|보여|띄워)", t)
    if not m:
        m = re.search(r"^(?P<what>.*?)\s*(?P<kind>" + _KIND_ALONE + r")\s*(을\s*|를\s*)?(좀\s*)?"
                      r"(?P<act>찾아|열어|어디|켜|보여|띄워)", t)
    if not m:
        return None
    what = m.group("what") or ""
    when = ""
    wm = re.match(r"^(오늘|어제|그저께|그제|이번\s*주|지난\s*주|최근에?|방금|아까)\s*", what)
    if wm:
        when = wm.group(1).replace(" ", "")
        what = what[wm.end():]
    words = []
    for w in what.split():
        if w in _FILE_FILLER:
            continue
        w = re.sub(r"(을|를|이|가|은|는|의|에서|에|라는|이라는|라고)$", "", w)
        if w and w not in _FILE_FILLER and not re.fullmatch(r"(바탕\s*화면|문서|다운로드)", w):
            words.append(w)
    kind = (m.group("kind") or "").lower()
    if not words and not kind and not when:
        return None
    if not words and not when and not re.search(r"(파일|문서)", t):   # '엑셀 켜줘' 는 프로그램 실행
        return None
    act = "find" if m.group("act") in ("찾아", "어디") else "open"
    return {"words": words[:4], "kind": kind, "when": when, "act": act}


# ---- 영상(유튜브) 조작: 유튜브 창을 앞으로 가져와서 단축키
_NUM = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6,
        "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "스무": 20, "이십": 20, "삼십": 30, "사십": 40, "오십": 50,
        "육십": 60, "십": 10, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5}


def _secs(s: str | None, unit: str | None) -> int:
    if not s:
        return 10
    s = s.strip()
    n = int(s) if s.isdigit() else _NUM.get(s, 10)
    return n * 60 if unit and unit.startswith("분") else n


def parse_video(t: str):
    m = re.fullmatch(r"(?:영상\s*)?(?:(\d+|[가-힣]{1,2})\s*(초|분)\s*)?(?:만\s*)?(뒤로|되감아|되감기|뒤로\s*감아|뒤로\s*감기|뒤로\s*돌려|앞으로\s*감아|앞으로\s*감기|빨리\s*감아|빨리\s*감기|앞으로|건너뛰어|넘겨)"
                     r"\s*(가|가\s*줘|해|줘|해\s*줘|감아\s*줘|돌려\s*줘)?\s*(줘|요)?", t)
    if m and (m.group(1) or not re.fullmatch(r"(앞으로|넘겨|건너뛰어)", m.group(3))):
        back = m.group(3).startswith(("뒤", "되"))
        n = max(1, min(30, round(_secs(m.group(1), m.group(2)) / 10)))
        return "yt_key", {"keys": ["j" if back else "l"], "times": n,
                          "say": f"{n * 10}초 {'뒤로' if back else '앞으로'} 갔어요."}
    m = re.fullmatch(r"(?:영상\s*)?(앞으로|뒤로)\s*(\d+|[가-힣]{1,2})\s*(초|분)\s*(?:만)?\s*(?:가|가\s*줘|감아|감아\s*줘|돌려|돌려\s*줘|넘겨|넘겨\s*줘|해|해\s*줘)?\s*(줘|요)?", t)
    if m:   # '앞으로 10초', '뒤로 30초만 돌려' 처럼 방향을 먼저 말해도
        back = m.group(1) == "뒤로"
        n = max(1, min(30, round(_secs(m.group(2), m.group(3)) / 10)))
        return "yt_key", {"keys": ["j" if back else "l"], "times": n,
                          "say": f"{n * 10}초 {'뒤로' if back else '앞으로'} 갔어요."}
    if re.fullmatch(r"(영상\s*)?(처음부터|맨\s*처음부터)\s*(다시)?\s*(틀어|봐|재생)?" + _TAIL, t):
        return "yt_key", {"keys": ["0"], "times": 1, "say": "처음부터 틀었어요."}
    if re.fullmatch(r"(영상\s*)?자막\s*(좀\s*)?(켜|꺼|보여|없애|띄워)" + _TAIL, t):
        return "yt_key", {"keys": ["c"], "times": 1, "say": "자막을 바꿨어요."}
    m = re.fullmatch(r"(영상\s*)?(?:재생\s*)?(?:속도|배속)?\s*(?:좀\s*)?(빠르게|느리게|올려|내려|높여|낮춰)\s*(해|틀어)?" + _TAIL, t)
    if m and re.search(r"(속도|배속|빠르게|느리게)", t):
        up = m.group(2) in ("빠르게", "올려", "높여")
        return "yt_key", {"keys": ["shift", "." if up else ","], "times": 1,
                          "say": "조금 빠르게 했어요." if up else "조금 느리게 했어요."}
    m = re.fullmatch(r"(?:영상\s*)?(?:속도\s*)?(0|1|2|영|일|이|한|두|보통|원래)\s*(?:(?:점|\s)\s*(25|5|75|이오|오|칠오))?\s*(배속|배|속도)\s*(으로|로)?\s*(해|틀어|바꿔|맞춰)?" + _TAIL, t)
    if m:
        head = {"영": "0", "일": "1", "이": "2", "한": "1", "두": "2", "보통": "1", "원래": "1"}.get(m.group(1), m.group(1))
        tail = {"이오": "25", "오": "5", "칠오": "75"}.get(m.group(2) or "", m.group(2) or "")
        v = head + ("." + tail if tail else "")
        if m.group(1) in ("보통", "원래") or m.group(3) != "속도" or tail:
            steps = {"0.5": 1, "0.75": 2, "1": 3, "1.25": 4, "1.5": 5, "1.75": 6, "2": 7}.get(v)
            if steps is not None:
                return "yt_speed", {"steps": steps, "say": f"{v}배속으로 했어요." if v != "1" else "보통 속도로 했어요."}
    return None


# ---- 브라우저·편집 단축키 (지금 앞에 있는 창에)
_KEYS = [
    (r"((크롬|엣지|브라우저|인터넷)\s*(에서|에)?\s*)?(새\s*탭|탭\s*하나\s*더|새\s*창)\s*(좀\s*)?(열어|띄워|만들어|켜)?", ["ctrl", "t"], "새 탭을 열었어요."),
    (r"(이\s*)?탭\s*(좀\s*)?(닫아|꺼|없애)", ["ctrl", "w"], "탭을 닫았어요."),
    (r"(닫은\s*탭|방금\s*닫은\s*탭)\s*(다시\s*)?(열어|살려|복구)", ["ctrl", "shift", "t"], "닫은 탭을 다시 열었어요."),
    (r"(뒤로\s*가기|뒤로\s*가|이전\s*페이지(로)?(\s*가)?|전\s*페이지(로)?(\s*가)?)", ["alt", "left"], "이전 페이지로 갔어요."),
    (r"(앞으로\s*가기|다음\s*페이지(로)?(\s*가)?)", ["alt", "right"], "다음 페이지로 갔어요."),
    (r"(새로\s*고침|새로\s*고쳐|페이지\s*새로\s*불러)\s*(해)?", ["f5"], "새로 고쳤어요."),
    (r"(맨\s*위로|제일\s*위로|위로\s*끝까지)\s*(가|올려|올라가)?", ["home"], "맨 위로 갔어요."),
    (r"(맨\s*아래로|맨\s*밑으로|제일\s*아래로|끝까지\s*내려)\s*(가|내려|내려가)?", ["end"], "맨 아래로 갔어요."),
    (r"((화면|글자|글씨|페이지)\s*(좀\s*)?(확대|크게)|(화면\s*)?(좀\s*)?확대)\s*(해|키워)?", ["ctrl", "="], "크게 했어요."),
    (r"((화면|글자|글씨|페이지)\s*(좀\s*)?(축소|작게)|(화면\s*)?(좀\s*)?축소)\s*(해|줄여)?", ["ctrl", "-"], "작게 했어요."),
    (r"(화면|글자|글씨|페이지)\s*(원래\s*크기|원래대로\s*크기)(로)?", ["ctrl", "0"], "원래 크기로 했어요."),
    (r"(이거|이걸|선택한\s*거)?\s*(좀\s*)?복사\s*(해|하기)?", ["ctrl", "c"], "복사했어요."),
    (r"(여기에?\s*)?(붙여\s*넣어|붙여\s*넣기|붙여\s*줘|붙여)", ["ctrl", "v"], "붙여 넣었어요."),
    (r"(전부|전체|다|모두)\s*(선택|골라)\s*(해)?", ["ctrl", "a"], "전부 선택했어요."),
    (r"(이\s*페이지|이거|여기)?\s*(에서)?\s*(찾기|검색창)\s*(열어|띄워)?", ["ctrl", "f"], "찾기 창을 열었어요."),
]


_KEY_NAMES = {"엔터": "enter", "엔터키": "enter", "입력": "enter", "스페이스": "space", "스페이스바": "space",
              "띄어쓰기": "space", "esc": "esc", "이에스씨": "esc", "이스케이프": "esc", "탭": "tab", "탭키": "tab",
              "백스페이스": "backspace", "지우기": "backspace", "딜리트": "delete", "위": "up", "아래": "down",
              "위쪽": "up", "아래쪽": "down", "왼쪽": "left", "오른쪽": "right", "f5": "f5", "f11": "f11"}

# 손: 눌러도 되돌리기 쉬운 이름이 아닌 버튼은 말로 한 번 더 확인 (보내기·결제·삭제 등)
RISKY_CLICK = re.compile(r"(보내|전송|삭제|지우|탈퇴|해지|확정|제출|예약하|등록하|설치)")
# 돈·로그인·약관은 말로 확인해도 누르지 않고 지훈님께 남김 (결제는 직접)
HANDS_OFF_CLICK = re.compile(r"(결제|구매|구입|주문|송금|이체|입금|충전|로그인|비밀번호|동의|약관|서명|가입)")


def parse_keys(t: str):
    for pat, keys, say in _KEYS:
        if re.fullmatch(pat + _TAIL, t):
            return "hotkey", {"keys": keys, "say": say}
    # 키 하나 누르기 ('엔터 눌러', '스페이스바 쳐', 'esc 눌러')
    m = re.fullmatch(r"([가-힣a-z0-9]{1,6}?)\s*(키|키를|키\s*좀|를|을)?\s*(좀\s*)?(한\s*번\s*)?(눌러|쳐|입력해)" + _TAIL, t)
    if m and m.group(1).replace(" ", "") in _KEY_NAMES:
        key = _KEY_NAMES[m.group(1).replace(" ", "")]
        return "hotkey", {"keys": [key], "say": "눌렀어요."}
    return None


def parse_click(t: str):
    """눈+손: '확인 버튼 눌러', '다음 클릭해', '구독 눌러 줘' -> 앞 창에 보이는 글자를 찾아 누름 (PC 안에서만 읽음)."""
    m = re.fullmatch(r"(.{1,24}?)\s*(이라고\s*(써\s*있는|적힌|된)\s*|라고\s*(써\s*있는|적힌|된)\s*)?"
                     r"(버튼|링크|탭|메뉴|항목|글자|아이콘)?\s*(을|를|이|가)?\s*(좀\s*)?(한\s*번\s*)?"
                     r"(눌러|클릭해|클릭|선택해|골라)" + _TAIL, t)
    if not m:
        return None
    name = m.group(1).strip()
    name = re.sub(r"^(화면\s*에\s*있는|화면에서|여기\s*있는|여기서|저기\s*있는|거기\s*있는)\s*", "", name).strip()
    if not name or re.fullmatch(r"(이거|저거|그거|이것|저것|그것|여기|저기|거기|아무거나|뭐|다시|한\s*번\s*더|또|더|그만)", name):
        return None
    if name.replace(" ", "") in _KEY_NAMES:
        return None
    return "click_text", {"name": name, "risky": bool(RISKY_CLICK.search(name)),
                          "hands_off": bool(HANDS_OFF_CLICK.search(name))}
