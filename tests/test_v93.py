"""빨리·뭉개 말할 때 붙는 군말과 끝맺음 (실제 실패 종류: '클로드 영상 멈춰줘', '카톡 커줘', '음소거 해줄래')."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from commands import _parse_two, parse, tidy_request  # noqa: E402
import correct  # noqa: E402

BASE = {
    "유튜브 일시정지해줘": "media", "영상 멈춰줘": "media", "다시 재생해줘": "media", "다음 영상 틀어줘": "media",
    "소리 줄여줘": "volume", "볼륨 올려줘": "volume", "음소거 해줘": "volume",
    "유튜브 켜줘": "open", "크롬 열어줘": "open", "카톡 켜줘": "open",
    "유튜브 꺼줘": "close", "크롬 닫아줘": "close",
    "10분 뒤에 알려줘": "reminder", "메모해줘 우유 사기": "memo",
    "유튜브에서 침착맨 틀어줘": "youtube", "잠뜰 영상 틀어줘": "youtube",
    "10초 앞으로": "media", "뒤로 10초": "media", "전체화면 해줘": "media",
}


def variants(s):
    out = {s, s.replace(" ", ""), s.replace("줘", "주라"), s.replace("줘", "줄래"), s.replace("줘", "줘요"),
           s.replace("줘", "좀"), s.replace("줘", "죠"), s.replace("해줘", "해봐"), s.replace("줘", "주세요"),
           "클로드 " + s, "클로드야 " + s, "어 " + s, "음 " + s, "저기 " + s, s + " 빨리", s + " 좀", s + " 부탁해",
           "어 클로드 " + s + " 빨리", s.replace("켜", "커"), s.replace("꺼", "거"), s.replace("유튜브", "유투브"),
           s.replace("일시정지", "일시 정지"), s.replace("볼륨", "보륨"), s.replace("줄여", "줄려"),
           s.replace("알려", "알랴"), s + "?"}
    return sorted(out)


CASES = [(v, k) for s, k in BASE.items() for v in variants(s)]


@pytest.mark.parametrize("text,kind", CASES)
def test_fast_speech_still_a_command(text, kind):
    assert parse(correct.local_fix(text, [])).kind not in ("chat", "empty"), text


CHAT = ["어 오늘 진짜 피곤하다", "그 영화 재밌었어", "클로드 너는 뭘 좋아해", "음 배고프다 뭐 먹지", "아 짜증나 좀",
        "그거 켜 봤는데 안 되더라", "유튜브 보다가 잠들었어", "어 그래 고마워", "아 진짜 웃기다 ㅋㅋ", "저 사람 누구야",
        "그 노래 제목이 뭐였지", "야 너 똑똑하다", "음 그건 좀 아닌 것 같아", "클로드야 오늘 기분 어때", "혹시 나 기억해",
        "어제 크롬 켜놨었는데 렉 걸렸어", "카톡 커플 이모티콘 뭐가 좋아", "그거 꺼진 거 같아", "저 볼륨 얘기한 거 아니야",
        "아 소리 너무 크다 빨리"]


@pytest.mark.parametrize("text", CHAT)
def test_chat_not_turned_into_command(text):
    assert parse(text).kind == _parse_two(text).kind


@pytest.mark.parametrize("text,want", [
    ("어 클로드 카톡 커주라 빨리", "카톡 켜줘"),
    ("음소거 해줄래?", "음소거 해줘"),
    ("크롬 열어좀", "크롬 열어줘"),
    ("소리 줄려줘", "소리 줄여줘"),
    ("10분 뒤에 알랴줘", "10분 뒤에 알려줘"),
    ("저기 유튜브 꺼주세요 부탁해", "유튜브 꺼줘"),
])
def test_tidy_request(text, want):
    assert tidy_request(text) == want


def test_clear_command_kept_as_is():
    # 원래 말로 알아들으면 군말 걷기를 하지 않음 ('클로드 코드 켜줘'의 '클로드'를 지우지 않게)
    a = parse("클로드 코드 켜줘")
    assert a.kind != "chat"
    assert "클로드" in str(a.params)
