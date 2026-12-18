"""v.107: .103·.105 호출 판단 뒤 생길 수 있는 부류 점검 — 이름 뒤 덧말, 부르는 말 변형,
비슷한 소리의 다른 낱말(hard negative), 사람끼리 대화 모드에서 빠져나오기."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import pytest  # noqa: E402

import addressed  # noqa: E402
from text_utils import find_wake  # noqa: E402

W = ["클로드"]


@pytest.mark.parametrize("text,cmd", [
    ("볼륨 줄여 클로드 좀", "볼륨 줄여"),
    ("유튜브 꺼줘 클로드 빨리 좀", "유튜브 꺼줘"),
    ("볼륨 줄여 클로드씨", "볼륨 줄여"),
    ("다음 영상 틀어 클로드님", "다음 영상 틀어"),
    ("클로드 볼륨 줄여 좀", "볼륨 줄여 좀"),
])
def test_name_with_trailing_words(text, cmd):
    w = find_wake(text, W)
    assert w and w[0] == cmd, (text, w)


@pytest.mark.parametrize("text", ["클로드 좀", "야 클로드 좀", "클로드 빨리"])
def test_name_plus_filler_is_just_a_call(text):
    w = find_wake(text, W)
    assert w is not None and w[0] == "", (text, w)


@pytest.mark.parametrize("text", ["창 클로즈 해줘", "클로즈업 해봐", "이거 클로즈", "클로저 함수 말하는 거야",
                                  "사진 클라우드에 올렸어 클라우드"])
def test_sound_alike_words_are_not_calls(text):
    w = find_wake(text, W)
    assert not w, (text, w)
    assert not find_wake(text, W, 0.75, loose=False)


def test_people_talking_ends_after_two_turns_with_me():
    g = addressed.Gate(None)
    now = time.time()
    g.note_other("밥 먹었어?", now)
    g.note_other("응 아까", now + 2)
    assert g.chatter(now + 3)
    g.addressed_now(now + 10)
    assert g.chatter(now + 11)          # 한 번 불렀다고 바로 풀리지는 않음 (친구가 아직 옆에)
    g.addressed_now(now + 20)
    assert not g.chatter(now + 21)      # 옆 사람 말 없이 두 번 이어서 나와 주고받으면 풂


def test_side_talk_between_resets_streak():
    g = addressed.Gate(None)
    now = time.time()
    g.note_other("a", now)
    g.note_other("b", now + 1)
    g.addressed_now(now + 5)
    g.note_other("c", now + 6)
    g.addressed_now(now + 8)
    assert g.chatter(now + 9)
