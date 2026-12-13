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
    (r"^(이|지금|현재)?\s*(창)?\s*(좀\s*)?(최소화|내려\s*놔|작게\s*내려)\s*(해|시켜)?" + _TAIL, "min"),
    (r"^(이|지금|현재)?\s*(창)?\s*(좀\s*)?(최대화|크게\s*키워|꽉\s*채워)\s*(해|시켜)?" + _TAIL, "max"),
    (r"^(바탕\s*화면|바탕화면|데스크톱|데스크탑)\s*(좀\s*)?(보여|띄워|봐|가|로\s*가)" + _TAIL, "desktop"),
    (r"^(창|화면|창들?)\s*(을\s*|를\s*)?(다|전부|모두|싹)\s*(내려|최소화|숨겨|치워)" + _TAIL, "desktop"),
    (r"^(전체\s*화면|풀\s*스크린|풀스크린|큰\s*화면)\s*(으로|로)?\s*(해|바꿔|봐|보자|키워|만들어)?" + _TAIL, "fullscreen"),
    (r"^(전체\s*화면|풀\s*스크린|풀스크린)\s*(끝|나가|빠져|해제|그만)", "fullscreen_off"),
]


def _clean_name(s: str) -> str:
    s = re.sub(r"^(그|저|이|지금|현재|켜져 ?있는|열려 ?있는|아까 켠|방금 켠)\s+", "", s.strip())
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
        return "undo", {}
    # 소리 조금 더 ('좀 더 크게', '더 줄여', '음소거 풀어')
    if re.fullmatch(r"(소리|볼륨)?\s*(좀\s*)?(조금\s*)?더\s*(크게|키워|올려)\s*(해|틀어)?" + _TAIL, t):
        return "volume", {"dir": "up", "amount": 10}
    if re.fullmatch(r"(소리|볼륨)?\s*(좀\s*)?(조금\s*)?더\s*(작게|줄여|낮춰|내려)\s*(해|틀어)?" + _TAIL, t):
        return "volume", {"dir": "down", "amount": 10}
    if re.fullmatch(r"(음소거|뮤트)\s*(좀\s*)?(풀어|해제|꺼|끝)\s*(해)?" + _TAIL, t):
        return "volume", {"dir": "mute"}
    # 'X 노래 틀어줘' -> 유튜브에서 바로 재생 ('노래 틀어줘'처럼 무엇인지 없으면 AI 가 앞말을 보고 고름)
    m = re.fullmatch(r"(.+?)\s*(의\s*)?(노래|음악|곡|플리|플레이리스트|뮤비|뮤직비디오)\s*(좀\s*)?(하나\s*)?(틀어|재생해|재생|들려)" + _TAIL, t)
    if m and not re.search(r"(에서|으로|로)(\s|$)", m.group(1)) and not re.fullmatch(r"(그|저|이|아까|아까 그|방금|그런|아무|아무거나|다른|다음|이전|그 다음)", m.group(1).strip()):
        return "youtube", {"query": f"{m.group(1).strip()} {m.group(3)}".strip(), "play": True}
    # 방금 한 말 다시
    if re.fullmatch(r"(뭐라고|뭐라고요|뭐라구|네\?|응\?|다시\s*말해|다시\s*말해\s*줘|다시\s*한\s*번\s*말해\s*줘?|못\s*들었어|잘\s*못\s*들었어)\s*(요)?", t):
        return "repeat", {}
    # 지금 나오는 노래·영상 제목
    if re.fullmatch(r"(이|지금|지금 나오는|지금 틀어진|이거|방금 나온)\s*(노래|곡|음악|영상|거)\s*(제목\s*)?(이\s*|가\s*)?(뭐야|뭐지|뭐예요|뭐에요|알려\s*줘?|누구\s*노래야?)", t):
        return "now_playing", {}
    # 고마워·잘했어 (AI 를 기다리지 않고 바로)
    if re.fullmatch(r"(고마워|고맙다|고마워요|고맙습니다|감사합니다|감사해|땡큐|thank you|잘했어|잘했다|잘했어요|최고야?|수고했어)\s*(요)?\s*(클로드)?", t):
        return "thanks", {}
    fq = _file_query(t)
    if fq:
        return "find_file", fq
    # 지금 보고 있는 것 닫기 ('이거 꺼 줘', '지금 보는 거 닫아')
    if re.fullmatch(r"(이거|이것|얘|지금\s*(보는|켜진|켜져\s*있는|열린|열려\s*있는|틀어\s*놓은)\s*(거|것|창|탭)|이\s*탭|앞에\s*있는\s*(거|창))"
                    r"\s*(좀\s*)?(닫아|꺼|종료\s*해|종료)\s*(버려)?" + _TAIL, t):
        return "window", {"op": "close"}
    # 휴지통 비우기 (되돌릴 수 없어서 말로 확인받음)
    if re.search(r"휴지통\s*(을\s*|를\s*)?(좀\s*)?(비워|비우|정리|청소)", t):
        return "recycle_empty", {}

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

    # 창 바꾸기 ('카톡 창으로 바꿔줘', '디스코드로 넘어가줘', '크롬 띄워줘'는 여는 거라 제외)
    m = re.search(r"^(.+?)\s*(?:창)?\s*(?:으로|로)\s*(?:좀\s*)?(?:바꿔|넘어가|넘어 가|전환|이동|돌아가|돌아 가|가\s*줘|가자|가)" + _TAIL, t)
    if m:
        name = _clean_name(m.group(1))
        if name and name not in _NOT_APP and not re.search(r"(소리|볼륨|목소리|노치|팝업|원래|한국어|영어|다크|라이트|곡|노래|영상|화면|버전|모드|설정|페이지|탭|채널|처음|위|아래|앞|뒤|다음|이전)", name):
            return "switch_window", {"name": name}

    # 닫기/끄기 ('유튜브 좀 꺼줘', '크롬 닫아', '롤 종료해')
    m = re.search(r"^(.+?)\s*(?:좀\s*)?(?:꺼|끄고|닫아|닫고|종료해|종료|끝내|나가)\s*(?:줘|줄래|주세요|봐|라)?\s*$", t)
    if m:
        name = _clean_name(m.group(1))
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
