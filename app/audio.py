"""마이크 듣기.

Vosk(가벼운 한국어 음성인식, 인터넷 불필요)가 항상 켜져서 말을 문장 단위로 끊고
호출어를 찾습니다. 호출어가 들리거나 대화 중일 때만 그 문장을 Whisper 로 다시
정확하게 받아씁니다. 녹음은 어디에도 저장하거나 보내지 않습니다.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("audio")
RATE = 16000
BLOCK = 800  # 0.05초 단위 (말 끝을 더 촘촘히 확인)
SHORT_ANSWER_S = 0.15   # 대화 중 짧은 대답('응', '꺼')으로 칠 최소 목소리 길이
DROP_SILENCE_S = 1.5    # 글자 없는 소리를 이만큼 조용하면 버림 (다음 말과 붙지 않게)
PRE_ROLL = 8  # 말 시작 앞 0.4초도 같이 보냄


class AutoGain:
    """마이크에서 멀리 말해도 가까이 말한 것처럼 들리게 소리를 키워 줌 (자동 음량 맞춤).

    sensitivity 0~1: 클수록 작은 목소리도 사람 말로 보고, 더 많이 키움 (설정 '마이크 민감도').
    키우기는 말소리 크기를 천천히 따라가서 정하고, 잡음만 있을 때는 더 키우지 않음."""

    TARGET = 3500.0          # 말소리를 이 정도 크기(RMS)로 맞춤

    def __init__(self, sensitivity: float = 0.6):
        self.sens = max(0.0, min(1.0, float(sensitivity)))
        self.max_gain = 1.0 + 5.0 * self.sens        # 0.6 → 최대 4배
        self.speech = 0.0                            # 최근 말소리 크기 (키우기 전)
        self.gain = 1.0

    def set_sensitivity(self, sensitivity: float) -> None:
        self.sens = max(0.0, min(1.0, float(sensitivity)))
        self.max_gain = 1.0 + 5.0 * self.sens

    def voiced(self, rms: float, noise: float) -> bool:
        """키우기 전 소리 크기로 '사람 말'인지 판단 (민감도가 클수록 작은 소리도)."""
        k = 2.5 - 0.8 * self.sens                    # 0.6 → 잡음의 2배
        floor = 300.0 - 200.0 * self.sens            # 0.6 → 180
        return rms > noise * k and rms > floor

    def update(self, rms: float, voiced: bool) -> float:
        if voiced:
            self.speech = rms if rms > self.speech else self.speech * 0.98 + rms * 0.02
        elif self.speech:
            self.speech *= 0.9995                     # 조용하면 아주 천천히 잊음
        want = self.TARGET / self.speech if self.speech > 1 else 1.0
        want = max(1.0, min(self.max_gain, want))
        # 갑자기 커지지 않게 부드럽게 (줄이는 건 빨리)
        self.gain = want if want < self.gain else self.gain * 0.9 + want * 0.1
        return self.gain

    @staticmethod
    def apply(data: bytes, gain: float) -> bytes:
        if gain < 1.25:          # 거의 안 키울 때는 원래 소리 그대로 (가까이서 말할 때)
            return data
        x = np.frombuffer(data, dtype=np.int16).astype(np.float32) * gain
        return np.clip(x, -32000, 32000).astype(np.int16).tobytes()


def normalize_segment(audio: bytes, target_peak: float = 26000.0, max_gain: float = 8.0) -> bytes:
    """받아쓰기로 보내기 전에 한 문장 전체 크기를 맞춤 (멀리서 작게 말한 문장도 또렷하게)."""
    if not audio:
        return audio
    x = np.frombuffer(audio, dtype=np.int16).astype(np.float32)
    if not x.size:
        return audio
    peak = float(np.percentile(np.abs(x), 99.9))
    if peak < 50:
        return audio                                  # 거의 무음: 잡음만 키우지 않음
    g = min(max_gain, target_peak / peak)
    if 0.9 < g < 1.15:
        return audio
    return np.clip(x * g, -32000, 32000).astype(np.int16).tobytes()


@dataclass
class Segment:
    text: str           # Vosk 가 들은 글자
    audio: bytes        # 16kHz 16bit mono
    started: float
    ended: float
    voice_end: float = 0.0  # 마지막으로 목소리가 들린 시각 (반응 시간 재기용)
    conf: float = 1.0       # Vosk 가 얼마나 자신 있게 들었는지 (낱말 평균, 0~1)
    wake_hit: bool = False  # 호출어만 듣는 작은 귀가 '클로드'를 들었는지
    raw: bytes = b""        # 자동 음량을 거치기 전 소리 (문장 전체를 한 번에 크기만 맞춤)

    def clean_audio(self) -> bytes:
        """정확한 받아쓰기에 보낼 소리: 블록마다 음량을 바꾼 소리보다 덜 찌그러진 원래 소리."""
        return self.raw or self.audio


# 말이 아직 안 끝난 것 같은 끝말 ('유튜브에서', '그 뭐냐', '음') -> 조금 더 기다림
_MORE_TAIL = re.compile(r"(?:에서|에게|한테|으로|로|을|를|이랑|하고|랑|그리고|근데|그|저|이|그거|저거|뭐냐|뭐더라|"
                        r"음+|어+|아+|그러니까|있잖아|좀|막|약간|무슨|어떤|제일|진짜|완전)$")
# 이어지는 꼴 끝말 ('카톡에', '유튜브 열고', '켜면', '그래서', '보는데') — 다음 말이 곧 옴
_LINK_TAIL = re.compile(r"(?:[가-힣]에|[가-힣]고|[가-힣]면|[가-힣]는데|[가-힣]은데|[가-힣]니까|[가-힣]서|[가-힣]거나|[가-힣]든지|"
                        r"[가-힣]려고|[가-힣]도록|[가-힣]지만|아니라|말고)$")
_DIR_DONE = re.compile(r"(?:앞으로|뒤로|위로|아래로|밑으로|옆으로|처음으로|끝으로|맨\s*앞으로)$")
_LINK_NOT = {"최고", "그래서요", "어서", "여기서", "거기서"}
_FILLER_ONLY = re.compile(r"(?:음+|어+|아+|엄+|흠+|에+)")


def _filler_tail(last: str) -> bool:
    """끝말이 군말·토씨라 더 기다릴 꼴인지. '괜찮아', '알았어', '싫어'처럼 '아'·'어'로 끝맺은 말은 아님."""
    if not (_MORE_TAIL.search(last) and len(last) <= 6):
        return False
    if re.search(r"(?:음+|어+|아+)$", last) and not _FILLER_ONLY.fullmatch(last):
        return False
    return True


# 끝맺은 꼴 (시키는 말·묻는 말·맺는 말): 이렇게 끝나면 소리만 멈춰도 끝
_DONE_TAIL = re.compile(r"(줘|줘요|주세요|해|해요|하자|할래|해라|야|이야|요|까|니|냐|래|다|네|죠|세요|돼|켜|꺼|틀어|멈춰|"
                        r"그만|알겠어|고마워|됐어|맞아|아니|응|어|네|ㅇㅋ|오케이|줄여|키워|올려|내려|닫아|열어|넘겨|가|와|봐|"
                        r"[가-힣]아|[가-힣]어|라|잖아|거든|구나|군|지|걸|게)$")
# 혼자서도 다 끝난 짧은 말
_WHOLE = {"안녕", "응", "네", "예", "아니", "그래", "됐어", "고마워", "다음", "이전", "그만", "멈춰", "취소", "클로드", "좋아"}


def wants_more(partial: str) -> bool:
    """받아쓴 말이 덜 끝난 모양이면 True (말 끝 기다리는 시간을 늘림).
    끝말이 토씨·이음말이거나, '유튜브…'처럼 할 일 없이 이름만 말하고 잠깐 멈춘 경우.
    (소리 멈춤만이 아니라 문장 꼴로 끝을 정하는 생각은 openlive(Apache-2.0)의 Smart-Turn 설명을 참고, 코드는 우리 것)"""
    t = " ".join((partial or "").split())
    if not t:
        return False
    last = t.split(" ")[-1]
    if t in _WHOLE or last in _WHOLE and len(t.split()) <= 2 and last != "클로드":
        return False                     # '다음', '응 다음' — '음'으로 끝나도 다 끝난 말
    if _DIR_DONE.search(last):
        return False                     # '10초 앞으로', '창 위로' — '로'로 끝나도 다 한 말
    if _filler_tail(last):
        return True
    if _LINK_TAIL.search(last) and last not in _LINK_NOT and len(last) <= 6:
        return True
    return _bare_name_pause(t)


def finished(partial: str) -> bool:
    """'볼륨 줄여', '유튜브 꺼 줘', '괜찮아', '다음'처럼 끝맺은 꼴이면 True — 소리가 멈추면 덜 기다리고 바로 넘김."""
    t = " ".join((partial or "").split()).rstrip(" .,~…")
    if not t or wants_more(t):
        return False
    last = t.split(" ")[-1]
    if _FILLER_ONLY.fullmatch(last):
        return False
    if t in _WHOLE or t.endswith(("?", "!")):
        return True
    return bool(_DONE_TAIL.search(last)) and len(t.replace(" ", "")) >= 2


def turn_wait(partial: str, end_s: float, more_s: float) -> float:
    """말 끝 기다릴 시간: 덜 끝난 꼴이면 길게, 끝맺은 꼴이면 짧게, 모르면 보통.
    ('곧 다시 말할 확률'을 구간으로 나누는 생각은 issen-eot(Apache-2.0) 설명을 참고, 모델·코드는 쓰지 않음)"""
    if wants_more(partial):
        return more_s
    if finished(partial):
        return max(0.62, round(end_s - 0.15, 3))     # 0.6초 숨 고르기는 여전히 한 문장
    return end_s


def dangling(partial: str) -> bool:
    """'유튜브 그', '크롬 좀', '유튜브에서'처럼 끝말이 다음 말을 기다리는 꼴 (이름만 있는 건 아님)."""
    t = " ".join((partial or "").split()).rstrip(" .,~…")
    if not t or t in _WHOLE:
        return False
    last = t.split(" ")[-1]
    if last in _WHOLE or not _filler_tail(last):
        return False     # '들었어', '좋아'처럼 끝맺은 말 ('어'·'아'로 끝날 뿐)
    try:
        from commands import parse
        # '10초 앞으로', '창 위로', '소리 좀'처럼 그 자체로 할 일이 되는 말은 끊긴 조각이 아님
        kind = parse(t).kind
        if kind in ("chat", "empty"):
            return True
        # '유튜브 그', '유튜브에서' — 할 일 낱말 없이 이름에 토씨·'그'만 붙은 건 아직 덜 한 말
        return kind in ("youtube", "open_app", "search") and not re.search(
            r"(켜|꺼|틀|열|닫|찾|줘|해|봐|위로|아래로|앞으로|뒤로|다시|크게|작게)", t)
    except Exception:  # noqa: BLE001
        return False


_BARE_CACHE: dict[str, bool] = {}


def _bare_name_pause(t: str) -> bool:
    """'유튜브', '크롬 그' 처럼 이름만 있고 할 일·끝맺음이 없는 짧은 말이면 True."""
    if t in _BARE_CACHE:
        return _BARE_CACHE[t]
    toks = t.split()
    out = False
    if 1 <= len(toks) <= 3 and t.replace(" ", "") not in _WHOLE and toks[-1] not in _WHOLE \
            and not _DONE_TAIL.search(toks[-1]) and t[-1] not in "?!.":
        try:
            from commands import parse
            out = parse(t).kind in ("chat", "open_app", "youtube", "search") and \
                not re.search(r"(켜|꺼|틀|열|닫|찾|줘|해)", t)
        except Exception:  # noqa: BLE001
            out = False
    if len(_BARE_CACHE) > 200:
        _BARE_CACHE.clear()
    _BARE_CACHE[t] = out
    return out


def mean_conf(results: list) -> float:
    """Vosk 결과의 낱말별 conf 평균 (없으면 1.0)."""
    vals = [float(w.get("conf", 1.0)) for w in results or [] if isinstance(w, dict)]
    return sum(vals) / len(vals) if vals else 1.0


def wake_grammar(words: list[str]) -> str:
    """호출어만 듣는 작은 귀에 줄 낱말 목록 (나머지는 모두 [unk])."""
    out = []
    for w in words:
        w = (w or "").strip()
        if w and not w.isascii() and w not in out:
            out.append(w)
    return json.dumps(out + ["[unk]"], ensure_ascii=False)


class BargeWatch:
    """비서가 말하는 동안에도 '클로드', '클로드 그만'을 듣는 작은 귀.

    스피커 소리(비서 자기 목소리)도 마이크에 들어오므로, 말하는 동안의 평균 소리 크기를 따로 재서
    그보다 확실히 큰 소리가 섞였을 때만 '사람이 끼어들었다'고 봅니다(ratio). 무엇을 들었는지와
    ratio 를 on_barge(text, ratio) 로 넘기면, 멈출지는 비서가 지금 읽는 문장과 비교해서 정합니다.
    녹음은 어디에도 남기지 않습니다."""

    RESET_SEC = 3.0        # 사람 소리 없이 이만큼 지나면 (스피커 소리만 받아쓴 것) 비움

    def __init__(self, new_rec, on_barge):
        self.new_rec = new_rec
        self.on_barge = on_barge
        self.rec = None
        self.play = 0.0          # 말하는 동안 마이크 평균 크기 (스피커 소리 포함)
        self.frames = 0
        self.peak = 0.0          # 지금 듣는 말에서 가장 컸던 (크기 / 평균) 비율
        self.loud = 0            # 평균보다 큰 소리가 난 조각 수 (0.05초 단위)
        self.last_loud = 0.0
        self.last_text = ""

    def reset(self) -> None:
        self.rec = None
        self.play = 0.0
        self.frames = 0
        self.peak = 0.0
        self.loud = 0
        self.last_text = ""

    def feed(self, data: bytes, rms: float, now: float | None = None) -> None:
        now = now or time.time()
        if self.rec is None:
            self.rec = self.new_rec()
            self.last_loud = now
        self.frames += 1
        base = max(self.play, 150.0)
        ratio = rms / base
        # 평균은 천천히 따라가고, 사람이 크게 말하는 순간은 평균에 덜 섞음
        a = 0.2 if self.frames < 6 else (0.02 if ratio > 1.5 else 0.06)
        self.play = (1 - a) * self.play + a * rms if self.frames > 1 else rms
        if self.frames > 4 and ratio > 1.3:
            self.last_loud = now
            self.loud += 1
            self.peak = max(self.peak, ratio)
        try:
            if self.rec.AcceptWaveform(data):
                text = json.loads(self.rec.Result()).get("text", "").strip()
            else:
                text = json.loads(self.rec.PartialResult()).get("partial", "").strip()
        except Exception:  # noqa: BLE001
            text = ""
        if text and text != self.last_text:
            self.last_text = text
            try:
                # 0.25초 넘게 큰 소리가 나야 사람 말로 봄 (스피커 소리의 순간 튐은 무시)
                self.on_barge(text, self.peak if self.loud >= 5 else 0.0)
            except Exception:  # noqa: BLE001
                log.exception("끼어들기 처리 실패")
        if now - self.last_loud > self.RESET_SEC and (self.last_text or self.peak):
            self.rec = self.new_rec()
            self.peak = 0.0
            self.loud = 0
            self.last_text = ""
            self.last_loud = now


_HEADSET = ("headset", "headphone", "earphone", "earbud", "buds", "airpods", "헤드셋", "헤드폰", "이어폰",
            "hands-free", "handsfree", "wh-1000", "wf-1000", "arctis", "hyperx", "kraken", "blackshark")
_hs_cache = [0.0, False]


def output_is_headset() -> bool:
    """지금 소리가 헤드셋·이어폰으로 나가는지 (장치 이름으로 짐작). 헤드셋이면 스피커 소리가
    마이크로 거의 안 들어가서 '그만'만 말해도 멈추게 해도 안전합니다."""
    now = time.time()
    if now - _hs_cache[0] < 30:
        return _hs_cache[1]
    try:
        import sounddevice as sd
        name = str(sd.query_devices(kind="output").get("name", "")).lower()
        val = any(k in name for k in _HEADSET)
    except Exception:  # noqa: BLE001
        val = False
    _hs_cache[0], _hs_cache[1] = now, val
    return val



class SpeechGate:
    """'아직 말하는 중인가'를 Silero VAD 로 한 번 더 확인 (말 끝을 너무 일찍 자르지 않게).

    Silero VAD (MIT 라이선스) 는 faster-whisper 안에 이미 들어 있는 것을 씀. 새로 설치하지 않음.
    없거나, 버전이 달라 부르는 법이 안 맞거나, 한 번이라도 실패하면 조용히 꺼지고 예전처럼 동작함.
    """

    WINDOW = 512 * 18      # 최근 약 0.58초를 보고
    EVERY = 4              # 0.2초마다 한 번만 계산 (CPU 아낌)

    def __init__(self, model=None, threshold: float = 0.5, enabled: bool = True):
        self.model = model
        self.threshold = threshold
        self.prob = 0.0
        self.last_speech = 0.0
        self._ring = np.zeros(0, dtype=np.float32)
        self._n = 0
        if model is None and enabled:
            try:
                from faster_whisper.vad import get_vad_model
                self.model = get_vad_model()
                log.info("말 끝 확인에 Silero VAD 씀")
            except Exception as e:  # noqa: BLE001
                log.info("Silero VAD 없음, 소리 크기로만 말 끝 판단 (%s)", type(e).__name__)
                self.model = None

    def reset(self):
        self._ring = np.zeros(0, dtype=np.float32)
        self._n = 0
        self.prob = 0.0
        self.last_speech = 0.0

    def feed(self, raw: bytes, now: float) -> bool:
        """이번 조각까지 들어 보니 지금 말하는 중이면 True."""
        if self.model is None:
            return False
        try:
            a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            self._ring = np.concatenate([self._ring, a])[-self.WINDOW:]
            self._n += 1
            if self._n % self.EVERY == 0 and self._ring.size >= 512 * 4:
                n = self._ring.size // 512 * 512
                out = np.asarray(self.model(self._ring[-n:], num_samples=512, context_size_samples=64),
                                 dtype=np.float32).reshape(-1)
                # 앞쪽은 상태가 덜 데워졌으니 마지막 0.2초쯤만 봄
                self.prob = float(out[-6:].max()) if out.size else 0.0
                if self.prob >= self.threshold:
                    self.last_speech = now
            return self.last_speech > 0 and now - self.last_speech < 0.25
        except Exception as e:  # noqa: BLE001
            log.info("Silero VAD 가 실패해서 끔 (%s)", type(e).__name__)
            self.model = None
            return False


class Listener(threading.Thread):
    """문장이 끝날 때마다 on_segment(Segment), 말하는 도중 on_partial(str) 을 부릅니다."""

    def __init__(self, model_path: str, on_segment, on_partial=None, device=None, is_muted=None,
                 end_silence: float = 0.8, on_barge=None, sensitivity: float = 0.6,
                 want_all=None, wake_words=None, more_silence: float = 1.4, speech_gate: bool = True, tune=None):
        super().__init__(daemon=True, name="listener")
        self.model_path = model_path
        self.on_segment = on_segment
        self.on_partial = on_partial
        self.device = device
        self.is_muted = is_muted or (lambda: False)
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=200)
        self._stop = threading.Event()
        self.paused = threading.Event()
        self.level = 0.0          # 화면 파형 표시용 (0~1)
        self.last_voice = 0.0     # 마지막으로 사람 목소리 크기가 들린 시각
        self._noise = 300.0
        self.error: str | None = None
        # 목소리가 이 시간만큼 끊기면 문장이 끝난 걸로 봄.
        # Vosk 는 0.5초쯤 쉬면 혼자 문장을 끊어 버리는데, 그때 바로 대답하면
        # 말하다 잠깐 숨 쉬는 사이에 끊겨요. 그래서 Vosk 가 끊은 조각은 모아 두고
        # 이 시간만큼 조용할 때 한꺼번에 넘깁니다.
        self.end_silence = end_silence
        self.on_barge = on_barge     # 비서가 말하는 중에 들린 말 (끼어들기)
        self.aec = None              # 메아리 제거기 (있으면 마이크 소리에서 스피커 소리를 뺌)
        self.agc = AutoGain(sensitivity)   # 멀리서 말해도 같은 크기로
        # 대화 중이면 Vosk 가 한 글자도 못 알아들어도 문장을 넘김 (발음이 뭉개져도 정확한 받아쓰기로)
        self.want_all = want_all or (lambda: False)
        self.wake_words = list(wake_words or [])
        # 끝말이 '유튜브에서', '그 뭐냐' 처럼 덜 끝났으면 이만큼 기다림
        self.more_silence = max(end_silence, more_silence)
        self.use_speech_gate = speech_gate
        self.tune = tune           # 듣기 값 자동 맞춤 (autotune.AutoTune), 없으면 위 값 그대로
        if tune is not None:
            self.agc.set_sensitivity(tune.sensitivity())

    def _callback(self, indata, frames, time_info, status):
        try:
            self._q.put_nowait(bytes(indata))
        except queue.Full:
            pass

    def stop(self):
        self._stop.set()

    def run(self):
        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            model = Model(self.model_path)
        except Exception as e:
            self.error = f"음성인식 준비 실패: {e}"
            log.exception(self.error)
            return

        def new_rec():
            r = KaldiRecognizer(model, RATE)
            r.SetWords(True)   # 낱말마다 얼마나 자신 있는지(conf)
            return r

        def new_wake():
            # 호출어만 듣는 작은 귀: '클로드'와 [unk] 만 고르게 해서, 발음이 뭉개져도 호출어를 더 잘 잡음
            if not self.wake_words:
                return None
            try:
                return KaldiRecognizer(model, RATE, wake_grammar(self.wake_words))
            except Exception:  # noqa: BLE001
                log.info("호출어 전용 듣기를 못 만듦 (이 모델은 낱말 목록을 못 받음)")
                return None

        rec = new_rec()
        wake_rec = new_wake()
        gate = SpeechGate(enabled=self.use_speech_gate)
        wake_hit = False
        confs: list[float] = []
        voiced_blocks = 0
        barge = BargeWatch(new_rec, self.on_barge) if self.on_barge else None
        was_muted = False
        buf = bytearray()
        rawbuf = bytearray()      # 자동 음량 전 소리 (정확한 받아쓰기용)
        pre: deque[bytes] = deque(maxlen=PRE_ROLL)
        pre_raw: deque[bytes] = deque(maxlen=PRE_ROLL)
        in_speech = False
        seg_start = time.time()
        seg_last_voice = 0.0
        last_partial = ""
        held: list[str] = []  # Vosk 가 먼저 끊은 조각 (아직 말이 이어질 수 있음)
        gaps: list[float] = []  # 문장 안에서 쉰 길이 (자동 맞춤이 배움)
        voice_start = 0.0

        def emit(text: str, force: bool = False):
            nonlocal in_speech, last_partial, wake_hit, voiced_blocks, voice_start
            parts = [t for t in held + [text] if t]
            held.clear()
            text = " ".join(parts)
            audio = normalize_segment(bytes(buf))
            raw_audio = normalize_segment(bytes(rawbuf)) if rawbuf else b""
            rawbuf.clear()
            pre_raw.clear()
            hit = wake_hit
            tune = self.tune
            if tune is not None and (text or force) and (hit or self.want_all()):
                # 나한테 한 말일 때만 배움 (영상 소리·옆 사람 말로 값이 흔들리지 않게)
                try:
                    tune.note_segment(list(gaps), voice_start or seg_start, time.time())
                    tune.note_levels(self.agc.speech, self._noise)
                    self.agc.set_sensitivity(tune.sensitivity())
                    tune.save()
                except Exception:  # noqa: BLE001
                    log.exception("자동 맞춤 실패")
            gaps.clear()
            conf = sum(confs) / len(confs) if confs else 1.0
            confs.clear()
            buf.clear()
            pre.clear()
            in_speech = False
            last_partial = ""
            wake_hit = False
            voiced_blocks = 0
            voice_start = 0.0
            if text or (force and audio):
                self.on_segment(Segment(text, audio, seg_start, time.time(), seg_last_voice or time.time(),
                                        conf=conf, wake_hit=hit, raw=raw_audio))

        def take(raw_json: str) -> str:
            d = json.loads(raw_json)
            if d.get("result"):
                confs.append(mean_conf(d["result"]))
            return (d.get("text") or "").strip()

        def check_wake(chunk: bytes) -> None:
            nonlocal wake_hit, wake_rec
            if wake_rec is None or wake_hit:
                return
            try:
                if wake_rec.AcceptWaveform(chunk):
                    got = json.loads(wake_rec.Result()).get("text", "")
                else:
                    got = json.loads(wake_rec.PartialResult()).get("partial", "")
            except Exception:  # noqa: BLE001
                wake_rec = None
                return
            if any(w in got.split() for w in self.wake_words):
                wake_hit = True

        while not self._stop.is_set():
            try:
                with sd.RawInputStream(samplerate=RATE, blocksize=BLOCK, dtype="int16", channels=1,
                                       device=self.device, callback=self._callback):
                    log.info("마이크 듣기 시작 (장치: %s)", self.device or "기본")
                    self.error = None
                    while not self._stop.is_set():
                        try:
                            data = self._q.get(timeout=0.5)
                        except queue.Empty:
                            continue
                        ec = self.aec
                        if ec is not None:
                            data = ec.process(data)
                        now = time.time()
                        samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
                        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
                        # 주변 소음 크기를 천천히 따라감
                        if not in_speech and rms < self._noise * 2:
                            self._noise = 0.95 * self._noise + 0.05 * max(rms, 50)
                        voiced = self.agc.voiced(rms, self._noise)
                        g = self.agc.update(rms, voiced and not self.is_muted())
                        raw = data
                        data = AutoGain.apply(data, g)
                        self.level = min(1.0, rms * g / max(self._noise * g * 8, 2000))
                        muted = self.is_muted()
                        if self.paused.is_set() or muted:
                            # 내가 말하는 동안에는 보통 문장으로는 듣지 않고, '클로드 (그만)'만 따로 들음
                            if buf or last_partial or held:
                                held.clear()
                                rec = new_rec()
                                wake_rec = new_wake()
                                wake_hit, voiced_blocks = False, 0
                                confs.clear()
                                buf.clear()
                                rawbuf.clear()
                                in_speech = False
                            last_partial = ""
                            # 말하기·쉬기 전 소리가 다음 말 앞에 붙지 않게 (말 시작 앞 0.4초는 '지금' 소리만)
                            pre.clear()
                            pre_raw.clear()
                            if barge and muted and not self.paused.is_set():
                                barge.feed(raw, rms, now)   # 끼어들기는 키우기 전 소리로 (스피커 소리 키우지 않게)
                                was_muted = True
                            continue
                        if was_muted and barge:
                            barge.reset()
                            was_muted = False
                        if voiced:
                            if in_speech and seg_last_voice:
                                g = now - seg_last_voice - BLOCK / RATE
                                if g >= 0.12:
                                    gaps.append(g)
                            self.last_voice = now
                            seg_last_voice = now
                            if in_speech:
                                voiced_blocks += 1
                        if in_speech and gate.feed(raw, now) and not voiced:
                            # 소리는 작아도(뭉개거나 작게 말함) 사람 말이 이어지는 중이면 아직 끝 아님
                            seg_last_voice = now
                            voiced_blocks += 1
                        elif not in_speech and gate._n:
                            gate.reset()
                        if not in_speech:
                            if voiced:
                                in_speech = True
                                voice_start = now
                                gaps.clear()
                                seg_start = now - BLOCK / RATE * len(pre)
                                buf.extend(b"".join(pre))
                                rawbuf.extend(b"".join(pre_raw))
                                check_wake(b"".join(pre))   # '클'이 말 시작 앞부분에 들어 있을 수 있음
                                pre.clear()
                                pre_raw.clear()
                            else:
                                pre.append(data)
                                pre_raw.append(raw)
                        if in_speech:
                            buf.extend(data)
                            rawbuf.extend(raw)
                            check_wake(data)
                        if rec.AcceptWaveform(data):
                            got = take(rec.Result())
                            if not in_speech:
                                emit(got)
                                continue
                            # Vosk 가 먼저 끊어도 아직 넘기지 않고 모아 둠 (말 끊김 방지)
                            if got:
                                held.append(got)
                            last_partial = ""
                        else:
                            part = json.loads(rec.PartialResult()).get("partial", "").strip()
                            if part and part != last_partial:
                                last_partial = part
                                if self.on_partial:
                                    self.on_partial(" ".join(held + [part]))
                        # 정해 둔 시간만큼 조용하면 문장이 끝난 것
                        silent_for = now - seg_last_voice
                        # Vosk 가 못 알아들었어도, 대화 중이거나 호출어 귀가 '클로드'를 들었으면 넘김
                        # 대화 중엔 '응'·'꺼'처럼 아주 짧은 대답도 넘김 (Vosk 가 못 알아들어도 정확한 받아쓰기가 봄)
                        listening = self.want_all()
                        voiced_s = voiced_blocks * BLOCK / RATE
                        speechy = voiced_s >= (SHORT_ANSWER_S if listening and not wake_hit else 0.35)
                        force = speechy and (wake_hit or listening)
                        if self.tune is not None:
                            end_s, more_s = self.tune.end_silence(self.end_silence), self.tune.more_silence(self.more_silence)
                        else:
                            end_s, more_s = self.end_silence, self.more_silence
                        wait = turn_wait(" ".join(held + [last_partial]), end_s, more_s)
                        if (last_partial or held or force) and in_speech and silent_for >= wait:
                            tail = take(rec.FinalResult()) or last_partial
                            emit(tail, force=force)
                            rec = new_rec()
                            wake_rec = new_wake()
                            continue
                        if in_speech and not (last_partial or held or force) and silent_for >= max(wait, DROP_SILENCE_S):
                            # 글자도 못 잡은 짧은 소리: 들고 있으면 다음 말 앞에 붙어 버림 -> 버림
                            emit("", force=False)
                            rec = new_rec()
                            wake_rec = new_wake()
                            continue
                        # 너무 긴 문장은 끊어 줌 (15초)
                        if len(buf) > RATE * 2 * 15:
                            emit(take(rec.FinalResult()) or last_partial, force=force)
                            rec = new_rec()
                            wake_rec = new_wake()
            except Exception as e:
                self.error = f"마이크를 열 수 없어요: {e}"
                log.warning(self.error)
                time.sleep(3)  # 마이크가 다시 연결될 때까지 기다렸다가 재시도


def list_input_devices() -> list[tuple[int, str]]:
    try:
        import sounddevice as sd
        out = []
        for i, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0:
                out.append((i, d["name"]))
        return out
    except Exception:
        return []
