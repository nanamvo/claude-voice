"""'잠시만요' 뒤에 꼭 대답이나 안내가 오는지, 검색해서 알려주기, 사진 띄우기."""
import io
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import web_lookup  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402
from tts import Speaker  # noqa: E402


# ---------------------------------------------------------------- 말 알아듣기
def test_parse_search_answer_image():
    cases = {
        "손흥민 최근 경기 결과 검색해서 알려줘": ("web_answer", "손흥민 최근 경기 결과"),
        "ai 뉴스 검색해서 말해줘": ("web_answer", "ai 뉴스"),
        "내일 날씨 찾아서 알려줘": ("web_answer", "내일 날씨"),
        "고양이 사진 보여줘": ("image", "고양이"),
        "기린 이미지 좀 띄워줘": ("image", "기린"),
        "에펠탑은 어떻게 생겼어?": ("image", "에펠탑"),
    }
    for text, (kind, q) in cases.items():
        it = parse(text)
        assert it.kind == kind, (text, it)
        assert it.params["query"] == q, (text, it)
    assert parse("에펠탑 어떻게 생겼어").params["ask"] is True
    assert parse("고양이 사진 보여줘").params["ask"] is False
    for t in ("닫아", "사진 닫아", "창 닫아줘"):
        assert parse(t).kind == "image_close", t


def test_tell_me_without_time_is_not_reminder():
    assert parse("오늘 날씨 알려줘").kind == "web_answer"   # 지금 바뀌는 사실은 검색해서 대답
    assert parse("이따가 알려줘").kind == "reminder_ask"
    assert parse("이따가 5시에 알려줘").kind == "reminder"
    assert parse("유튜브에서 고양이 영상 보여줘").kind == "youtube"


# ---------------------------------------------------------------- 늦은 대답
def _speaker():
    sp = Speaker()
    sp.heard = []
    sp._synth = lambda text: None
    sp._sapi = lambda text: sp.heard.append(text)
    sp._play_mp3 = lambda p: None
    return sp


def test_say_stream_status_then_gives_up():
    sp = _speaker()
    gave_up = threading.Event()

    def slow():
        time.sleep(3)
        yield "늦은 대답이에요."
    t0 = time.time()
    out = sp.say_stream(slow(), filler="잠시만요", filler_after=0.1, status="찾는 중이에요",
                        status_after=0.3, give_up_after=0.6, on_give_up=gave_up.set)
    assert time.time() - t0 < 2
    assert out == "" and sp.timed_out and gave_up.is_set()
    assert sp.heard == ["잠시만요", "찾는 중이에요"]


def test_say_stream_normal_answer_not_timed_out():
    sp = _speaker()

    def quick():
        yield "첫 문장."
        yield "두 번째."
    out = sp.say_stream(quick(), filler="잠시만요", filler_after=1, status="찾는 중", status_after=2,
                        give_up_after=3)
    assert out == "첫 문장. 두 번째." and not sp.timed_out
    assert sp.heard == ["첫 문장.", "두 번째."]


# ---------------------------------------------------------------- 비서 흐름
def _assistant():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    return a


class SlowBrain:
    available = True

    def __init__(self):
        self.cancel = threading.Event()
        self.context = None

    def chat_stream(self, text, follow_up, state, context=""):
        self.context = context
        state["action"] = "none"
        while not self.cancel.is_set():
            time.sleep(0.02)
        return
        yield  # noqa

    def reset(self):
        pass


def test_slow_answer_opens_browser_and_says_so():
    a = _assistant()
    a.brain = SlowBrain()
    a.settings.update(filler_after_sec=0.05, status_after_sec=0.1, answer_timeout_sec=0.3)
    a.speaker._synth = lambda text: None
    a.speaker._sapi = lambda text: None
    a.speaker._play_mp3 = lambda p: None
    actions.performed.clear()
    a._chat("손흥민 최근 경기 결과 알려줘", False, query="손흥민 최근 경기 결과")
    assert a.brain.cancel.is_set()
    assert any(p[0] == "open_url" and "google" in p[1] for p in actions.performed)
    assert any("그만 기다릴게요" in s for s in a.said)


def test_web_answer_passes_found_text(monkeypatch):
    a = _assistant()

    class Brain:
        available = True
        cancel = threading.Event()
        def chat_stream(self, text, follow_up, state, context=""):
            self.context = context
            state["action"] = "none"
            yield "어제 경기는 2대 1로 이겼어요."
        def reset(self):
            pass
    a.brain = Brain()
    a.speaker.say_stream = lambda gen, **k: " ".join(gen)
    monkeypatch.setattr(web_lookup, "lookup", lambda q, budget=3.0, **k: web_lookup.Found(
        news=[{"title": "토트넘 2-1 승리", "source": "연합", "date": "2026-12-12"}], wiki=None))
    a.run_intent(parse("손흥민 최근 경기 결과 검색해서 알려줘"), "손흥민 최근 경기 결과 검색해서 알려줘", False)
    assert "토트넘 2-1 승리" in a.brain.context


def test_ai_computer_tag_on_question_does_not_start_agent():
    a = _assistant()
    started = []
    a._start_agent = lambda *x, **k: started.append(x)

    class Brain:
        available = True
        cancel = threading.Event()
        def chat_stream(self, text, follow_up, state, context=""):
            state["action"] = "computer"
            yield "화면 보면서 해 볼게요."
        def reset(self):
            pass
    a.brain = Brain()
    a.speaker.say_stream = lambda gen, **k: " ".join(gen)
    a._chat("ai 뉴스 검색해서 말해줘", False)
    assert started == []


def _png(color=(200, 80, 40)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), color).save(buf, "PNG")
    return buf.getvalue()


def test_image_intent_shows_pictures(monkeypatch):
    a = _assistant()
    shown = []
    a.ui.show_images = lambda imgs, caption="", seconds=15: shown.append((len(imgs), caption))
    monkeypatch.setattr(web_lookup, "fetch_images", lambda q, n=3: [_png(), _png((0, 0, 255))])
    a.run_intent(parse("기린 사진 보여줘"), "기린 사진 보여줘", False)
    assert shown == [(2, "기린")]
    assert any("사진이에요" in s for s in a.said)


def test_image_not_found_opens_browser(monkeypatch):
    a = _assistant()
    a.ui.show_images = lambda *x, **k: None
    actions.performed.clear()
    monkeypatch.setattr(web_lookup, "fetch_images", lambda q, n=3: [])
    a.run_intent(parse("기린 사진 보여줘"), "기린 사진 보여줘", False)
    assert any(p[0] == "open_url" and "tbm=isch" in p[1] for p in actions.performed)


def test_render_peek_card():
    from image_peek import render_peek, shadow_margin
    img = render_peek([_png(), _png((10, 200, 10)), _png((0, 0, 0))], caption="기린", scale=1.0)
    mg = shadow_margin(1.0)
    assert img.mode == "RGBA"
    # 큰 사진 300 + 작은 사진 150 + 여백, 사진 높이 225 + 설명 줄
    assert img.width - mg * 2 >= 470 and img.height - mg * 2 >= 280
    assert img.getpixel((0, 0))[3] == 0                       # 바깥은 투명
    assert img.getpixel((mg, mg))[3] < 200                    # 카드 모서리도 둥글게 (계단 없음)
    assert 0 < img.getpixel((img.width // 2, img.height - mg // 2))[3] < 255   # 아래 그림자


def test_render_peek_layout_follows_count():
    from image_peek import render_peek, shadow_margin
    mg = shadow_margin(1.0)
    one = render_peek([_png()], caption="기린")
    two = render_peek([_png(), _png((0, 200, 0))], caption="기린")
    three = render_peek([_png(), _png((0, 200, 0)), _png((0, 0, 200))], caption="기린")
    assert one.width - mg * 2 < 340 < two.width - mg * 2 == three.width - mg * 2
    # 사진 세 장이면 오른쪽 위·아래가 다른 사진
    x = mg + 14 + 300 + 8 + 75
    top, bottom = three.getpixel((x, mg + 40)), three.getpixel((x, mg + 200))
    assert top[:3] != bottom[:3]
    assert render_peek([b"not an image"]) is None


def test_peek_sits_right_under_notch():
    from image_peek import peek_top, shadow_margin
    assert peek_top(100, 1.25) + shadow_margin(1.25) == int(110 * 1.25)


def test_web_lookup_parses_news(monkeypatch):
    rss = ("<rss><channel><item><title>AI 새 모델 공개 - 한겨레</title><pubDate>Sat, 12 Dec 2026 10:00:00 GMT"
           "</pubDate><source>한겨레</source></item></channel></rss>").encode()
    monkeypatch.setattr(web_lookup, "_get", lambda url, timeout=3.0, limit=2_000_000: rss)
    items = web_lookup.news("ai")
    assert items and "AI 새 모델 공개" in items[0]["title"]


# ---------------------------------------------------------------- 받아쓰기 바로잡기
def test_local_fix_common_mistakes():
    from correct import local_fix
    names = ["유희왕 마스터 듀얼", "더지랜드"]
    assert local_fix("유투브 1시 정지", names) == "유튜브 일시정지"
    assert local_fix("다음 꼭 틀어줘", names) == "다음 곡 틀어줘"
    assert local_fix("더지렌드 켜줘", names) == "더지랜드 켜줘"
    assert local_fix("유희왕 마스터 듀어 열어줘", names) == "유희왕 마스터 듀얼 열어줘"
    assert local_fix("오늘 날씨 어때", names) == "오늘 날씨 어때"


def test_ai_fix_used_only_when_unsure(monkeypatch):
    a = _assistant()
    calls = []

    class Brain:
        available = True
        cancel = threading.Event()
        def fix_transcript(self, text, names, timeout=2.5):
            calls.append(text)
            return "유희왕 마스터 듀얼 열어줘"
        def reset(self):
            pass
    a.brain = Brain()
    monkeypatch.setattr(a, "_vocab", lambda: ["유희왕 마스터 듀얼"])
    text, intent = a._corrected("유형 마스터 D 열어줘")
    assert calls and text == "유희왕 마스터 듀얼 열어줘" and intent.kind == "open_app"
    calls.clear()
    text, intent = a._corrected("오늘 날씨 어때")
    assert calls == [] and text == "오늘 날씨 어때"


def test_clean_ai_rejects_made_up_text():
    from correct import clean_ai
    assert clean_ai("교정된 문장: 유튜브 일시정지", "유튜브 1시정지") == "유튜브 일시정지"
    assert clean_ai("오늘은 날씨가 맑고 기온은 영상 3도로 예상되며 오후에는 구름이 끼겠습니다", "유튜브 1시정지") \
        == "유튜브 1시정지"
