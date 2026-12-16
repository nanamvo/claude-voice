"""앞에 '유튜브·영상·노래'를 붙여 말한 재생 조작 (실제 실패 종류: '유튜브 10초 앞으로'가 창 앞으로 가져오기로, '뒤로 감기'·'잠깐 조용히 해'가 잡담으로)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from commands import parse  # noqa: E402

SUBJ = ["유튜브", "유투브", "영상", "동영상", "노래", "음악", "유튜브 앱에서", "영상 좀", "유튜브에서"]
ACTS = {
    "10초 앞으로": ("yt_key", "l"), "앞으로 10초": ("yt_key", "l"), "30초 뒤로": ("yt_key", "j"),
    "뒤로 감기": ("yt_key", "j"), "1분 뒤로 돌려": ("yt_key", "j"), "앞으로 감아 줘": ("yt_key", "l"),
    "멈춰": ("media", None), "일시정지 해줘": ("media", None), "다시 재생": ("media", None),
    "소리 줄여": ("volume", None), "볼륨 올려 줘": ("volume", None),
}


@pytest.mark.parametrize("subj", SUBJ)
@pytest.mark.parametrize("act", list(ACTS))
def test_subject_then_playback(subj, act):
    kind, key = ACTS[act]
    i = parse(f"{subj} {act}")
    assert i.kind == kind, (subj, act, i)
    if key:
        assert i.params["keys"] == [key]


@pytest.mark.parametrize("t", ["뒤로 감기", "되감기", "뒤로 감기 해 줘"])
def test_back_seek(t):
    i = parse(t)
    assert i.kind == "yt_key" and i.params["keys"] == ["j"]


@pytest.mark.parametrize("t", ["잠깐 조용히 해", "잠깐만 그만해", "일단 조용히", "제발 그만"])
def test_hush_with_lead(t):
    assert parse(t).kind == "hush"


@pytest.mark.parametrize("t,kind", [
    ("유튜브 앞으로 가져와", "switch_window"),     # 창 앞으로는 그대로
    ("유튜브 앱 창 위로", "switch_window"),
    ("유튜브 꺼", "close_app"),
    ("유튜브에서 님도 하셈 틀어줘", "youtube"),
    ("노래 틀어줘", "youtube"),
    ("유튜브 켜줘", "open_app"),
])
def test_not_stolen(t, kind):
    k = parse(t).kind
    assert k == kind or (kind == "youtube" and k in ("youtube", "media")) or (kind == "open_app" and k in ("open_app", "open_site", "youtube")), (t, k)
