"""다르게·빠르게 끝맺은 명령('꺼버려', '꺼 주시겠어요', '켜줄 수 있을까', '끄자', '꺼줘봐'),
가운데 끼어든 머뭇거림('유튜브 음 꺼줘', '크롬 그 뭐냐 켜줘'), '볼륨 50' 같은 숫자."""
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import refers  # noqa: E402
from commands import canonical_endings, parse  # noqa: E402

# 예전엔 이렇게 틀렸음: '유튜브 꺼줘봐' -> 유튜브에서 '꺼줘봐' 검색, '크롬 꺼버려' -> 못 알아들음, '유튜브 음 꺼줘' -> '유튜브 음' 창 찾기
CASES = [
    ("유튜브 꺼줘봐", "close_app", "유튜브"), ("유튜브 꺼 주시겠어요", "close_app", "유튜브"),
    ("유튜브 꺼 버려", "close_app", "유튜브"), ("크롬 꺼버려", "close_app", "크롬"), ("메모장 닫아버려", "close_app", "메모장"),
    ("유튜브 좀 끄자", "close_app", "유튜브"), ("크롬 켜자", "open_app", "크롬"), ("메모장 켜줄 수 있을까", "open_app", "메모장"),
    ("크롬 켜줄래", "open_app", "크롬"), ("크롬 켜 주실래요", "open_app", "크롬"), ("메모장 켜라", "open_app", "메모장"),
    ("유튜브 음 꺼줘", "close_app", "유튜브"), ("크롬 그 뭐냐 켜줘", "open_app", "크롬"), ("메모장 어 열어줘", "open_app", "메모장"),
    ("크롬 있잖아 꺼줘", "close_app", "크롬"),
]


@pytest.mark.parametrize("said,kind,name", CASES)
def test_ending_and_mid_filler_variants(said, kind, name):
    i = parse(said)
    assert i.kind == kind and i.params.get("name") == name, (said, i)


@pytest.mark.parametrize("said,amount", [("볼륨 50", 50), ("소리 30으로 해줘", 30), ("음량 70%", 70), ("볼륨 0", 0)])
def test_volume_number(said, amount):
    i = parse(said)
    assert i.kind == "volume" and i.params == {"dir": "set", "amount": amount}, (said, i)


def test_volume_out_of_range_not_set():
    assert parse("볼륨 200").kind != "volume" or parse("볼륨 200").params.get("amount") != 200


@pytest.mark.parametrize("said", ["음악 틀어줘", "어벤져스 틀어줘", "유튜브 꺼", "윤가놈 틀어줘", "소리 좀 줄여 줄래"])
def test_unchanged_meaning(said):
    # 끝맺음만 바꾸고 뜻은 그대로 (이름·검색어 안의 '음'·'어'는 지우지 않음)
    before = parse(said)
    assert canonical_endings(said).startswith(said.split()[0])
    assert before.kind != "chat", (said, before)


def test_reference_with_varied_ending():
    last = {"name": "메모장", "at": time.time() - 5}
    for s in ["그거 꺼버려", "저거 꺼 주세요", "그 창 닫아버려", "그거 끄자"]:
        r = refers.resolve(s, parse(s), last)
        assert r is not None and r.kind == "close_app" and r.params["name"] == "메모장", (s, r)


def test_middle_filler_keeps_names_with_same_sound():
    assert canonical_endings("음악 틀어줘") == "음악 틀어줘"
    assert canonical_endings("어벤져스 틀어줘") == "어벤져스 틀어줘"
    assert canonical_endings("유튜브에서 음 노래 틀어줘") == "유튜브에서 노래 틀어줘"
