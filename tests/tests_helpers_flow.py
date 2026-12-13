"""여러 시험에서 같이 쓰는 가짜 비서 만들기 (test_flow 와 같은 방식)."""
import time

import actions
from assistant import Assistant
from audio import Segment
from config import load_settings


class FakeBrain:
    available = True

    def __init__(self):
        self.calls = []

    def chat(self, text, follow_up):
        self.calls.append((text, follow_up))
        return {"speech": "대답이에요.", "action": "none"}

    def reset(self):
        pass


def make():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a.brain = FakeBrain()
    actions.performed.clear()
    return a


def seg(text):
    return Segment(text, b"", time.time(), time.time())
