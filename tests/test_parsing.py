import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from commands import parse, match_learned  # noqa: E402
from korean_time import parse_reminder, korean_number, say_time  # noqa: E402
from text_utils import find_wake, has_end_phrase, is_yes, is_no  # noqa: E402

NOW = datetime(2026, 12, 13, 14, 0, 0)  # 일요일 오후 2시


# ---------- 호출어
def test_wake_basic():
    assert find_wake("클로드 유튜브 켜줘", ["클로드"])[0] == "유튜브 켜줘"
    assert find_wake("야 클로드야 저장해줘", ["클로드"])[0] == "저장해줘"
    assert find_wake("클로드", ["클로드"])[0] == ""


def test_wake_misheard():
    assert find_wake("글로드 게임 켜줘", ["클로드"]) is not None
    assert find_wake("크로드", ["클로드"]) is not None


def test_wake_no_false():
    assert find_wake("오늘 점심 뭐 먹지", ["클로드"]) is None
    assert find_wake("클릭해 봐", ["클로드"]) is None
    assert find_wake("어제 친구가 그러는데 회사에서 클로드 쓴대", ["클로드"]) is None


def test_end_phrase():
    assert has_end_phrase("오케이 됐어", ["오케이 됐어", "끝"])
    assert has_end_phrase("수고했어 들어가 봐", ["수고했어", "들어가 봐"])
    assert has_end_phrase("끝", ["끝"])
    assert not has_end_phrase("끝말잇기 하자", ["끝"])


def test_yes_no():
    assert is_yes("응 꺼줘")
    assert is_yes("네")
    assert is_yes("그래")
    assert not is_yes("아니 취소해")
    assert is_no("아니야")
    assert not is_yes("어떤 게임 있어")


# ---------- 숫자/시간
def test_korean_number():
    assert korean_number("이십오") == 25
    assert korean_number("스물다섯") == 25
    assert korean_number("열두") == 12
    assert korean_number("세") == 3
    assert korean_number("15") == 15


def test_relative():
    r = parse_reminder("5분 뒤에 알려줘", NOW)
    assert r.due == NOW + timedelta(minutes=5)
    r = parse_reminder("1시간 반 뒤에 빨래 알려줘", NOW)
    assert r.due == NOW + timedelta(minutes=90) and "빨래" in r.label
    r = parse_reminder("십분 후에 라면 알려줘", NOW)
    assert r.due == NOW + timedelta(minutes=10) and r.label == "라면"


def test_timer():
    r = parse_reminder("3분 타이머 맞춰줘", NOW)
    assert r.kind == "timer" and r.due == NOW + timedelta(minutes=3)
    r = parse_reminder("타이머 30초", NOW)
    assert r.due == NOW + timedelta(seconds=30)


def test_absolute():
    r = parse_reminder("오후 3시 반에 회의 알림 맞춰줘", NOW)
    assert r.due == datetime(2026, 12, 13, 15, 30) and r.label == "회의"
    r = parse_reminder("내일 아침 9시에 깨워줘", NOW)
    assert r.due == datetime(2026, 12, 14, 9, 0)
    r = parse_reminder("세 시에 알려줘", NOW)   # 오후 2시 기준 -> 오후 3시
    assert r.due == datetime(2026, 12, 13, 15, 0)
    r = parse_reminder("1시에 약 먹으라고 알려줘", NOW)  # 오후 2시 기준 -> 다음 새벽 1시
    assert r.due == datetime(2026, 12, 14, 1, 0) and "약" in r.label


def test_say_time():
    assert say_time(datetime(2026, 12, 13, 15, 30), NOW) == "오후 3시 30분"
    assert say_time(datetime(2026, 12, 14, 9, 0), NOW) == "내일 오전 9시"


# ---------- 명령
def k(text):
    return parse(text).kind


def test_youtube():
    i = parse("유튜브 켜줘")
    assert i.kind == "youtube" and i.params["query"] is None
    i = parse("유튜브에서 침착맨 틀어줘")
    assert i.kind == "youtube" and i.params["query"] == "침착맨"
    i = parse("유튜브에서 로파이 음악 검색해줘")
    assert i.params["query"] == "로파이 음악"


def test_open_app_and_game():
    assert k("게임 켜줘") == "game_choose"
    i = parse("마인크래프트 켜줘")
    assert i.kind == "open_app" and i.params["name"] == "마인크래프트"
    i = parse("카카오톡 좀 열어줘")
    assert i.kind == "open_app" and i.params["name"] == "카카오톡"
    i = parse("롤 게임 실행해줘")
    assert i.params["name"] == "롤"


def test_save_and_power():
    assert parse("저장해줘").params["keys"] == ["ctrl", "s"]
    assert parse("저장").kind == "hotkey"
    i = parse("컴퓨터 꺼줘")
    assert i.kind == "power" and i.params["cmd"] == "shutdown" and i.params["confirm"]
    assert parse("재부팅해줘").params["cmd"] == "restart"
    assert parse("종료 취소해").params["cmd"] == "cancel"


def test_volume_media():
    assert parse("볼륨 올려줘").params == {"dir": "up", "amount": 10}
    assert parse("소리 좀 줄여").params["dir"] == "down"
    assert parse("볼륨 30으로 맞춰줘").params == {"dir": "set", "amount": 30}
    assert parse("음소거 해줘 소리").params["dir"] == "mute_on"
    assert parse("다음 곡").params["cmd"] == "next"


def test_reminder_intents():
    assert k("5분 뒤에 알려줘") == "reminder"
    assert k("알림 맞춰줘") == "reminder_ask"
    assert k("알림 목록 알려줘") == "reminder_list"
    assert k("타이머 취소해") == "reminder_cancel"


def test_time_search_chat():
    assert k("지금 몇 시야") == "time"
    assert k("시간 알려줘") == "time"
    i = parse("네이버에서 강남역 맛집 검색해줘")
    assert i.kind == "search" and i.params == {"query": "강남역 맛집", "engine": "naver"}
    assert k("오늘 기분이 좀 별로야") == "chat"
    assert k("파이썬이 뭐야") == "chat"


def test_learn_and_learned():
    assert k("새 명령 배워줘") == "learn"
    assert k("앞으로 작업 모드라고 하면 크롬이랑 카톡 켜줘") == "learn"
    learned = [{"name": "작업 모드", "triggers": ["작업 모드", "일 시작"], "actions": []}]
    assert parse("작업 모드", learned).kind == "learned"
    assert parse("작업모드 켜줘", learned).kind == "learned"
    assert match_learned("유튜브 켜줘", learned) is None


def test_youtube_play_and_search():
    i = parse("유튜브에서 아이유 노래 틀어줘")
    assert i.kind == "youtube" and i.params == {"query": "아이유 노래", "play": True}
    i = parse("유튜브에서 로파이 음악 검색해줘")
    assert i.params == {"query": "로파이 음악", "play": False}
    i = parse("크롬에서 유튜브 켜줘")
    assert i.kind == "youtube" and i.params["query"] is None
    assert parse("유튜브 뮤직 켜줘").kind == "open_site"


def test_web_search_and_sites():
    i = parse("크롬에서 오늘 환율 검색해줘")
    assert i.kind == "search" and i.params == {"query": "오늘 환율", "engine": "google"}
    i = parse("쿠팡에서 생수 검색해줘")
    assert i.params == {"query": "생수", "engine": "쿠팡"}
    i = parse("나무위키에서 아이언맨 찾아줘")
    assert i.params == {"query": "아이언맨", "engine": "나무위키"}
    i = parse("네이버 열어줘")
    assert i.kind == "open_site" and i.params["url"] == "https://www.naver.com"
    i = parse("지메일 켜줘")
    assert i.kind == "open_site" and "mail.google.com" in i.params["url"]
    i = parse("naver.com 열어줘")
    assert i.kind == "open_site" and i.params["url"] == "https://naver.com"
    assert parse("넷플릭스 켜줘").kind == "open_app"  # 설치돼 있으면 프로그램 먼저
    assert parse("카톡 켜줘").kind == "open_app"
