"""반응 속도 관련: 빠른 명령 길, 문장 단위로 바로 말하기."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import test_flow  # noqa: E402  (환경 변수 설정을 같이 씀)
from test_flow import make, seg  # noqa: E402

import actions  # noqa: E402
from brain import split_sentences  # noqa: E402


class CountingSTT:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def transcribe(self, audio):
        self.calls += 1
        return self.text


def test_fast_command_skips_whisper():
    a = make()
    a.stt = CountingSTT("클로드 저장해줘")
    a.handle_segment(seg("클로드 저장 해 줘"))
    assert a.stt.calls == 0, "저장 같은 확실한 명령은 Whisper 를 기다리지 않아야 함"
    assert any("ctrl" in str(x) and "s" in str(x) for x in actions.performed)


def test_youtube_still_uses_whisper_for_query():
    a = make()
    a.stt = CountingSTT("클로드 유튜브에서 아이유 노래 틀어줘")
    a.handle_segment(seg("클로드 유튜브 에서 아이 유 노래 틀어 줘"))
    assert a.stt.calls == 1
    assert any(k == "open_url" and "youtube.com/results" in v for k, v, *_ in actions.performed)


def test_follow_up_fast_volume():
    a = make()
    a.stt = CountingSTT("클로드")
    a.handle_segment(seg("클로드"))
    a.handle_segment(seg("볼륨 올려 줘"))
    assert a.stt.calls == 1  # '클로드'만 부를 때 한 번
    assert any("volume_up" in str(x) for x in actions.performed)


def test_split_sentences_streams_first_sentence():
    out, rest = split_sentences("네, 지금 서울은 맑아요. 기온은")
    assert out == ["네, 지금 서울은 맑아요."] and rest == "기온은"


class StreamBrain(test_flow.FakeBrain):
    def chat_stream(self, text, follow_up, state):
        state["action"] = "none"
        yield "첫 문장이에요."
        time.sleep(0.05)
        yield "두 번째 문장이에요."


def test_chat_stream_speaks_each_sentence():
    a = make()
    a.brain = StreamBrain()
    spoken = []
    a.speaker._synth = lambda t: None
    a.speaker._sapi = lambda t: spoken.append(t)
    a.handle_segment(seg("클로드 오늘 기분 어때"))
    assert spoken == ["첫 문장이에요.", "두 번째 문장이에요."]
