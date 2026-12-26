"""비서의 두뇌 흐름: 호출어 -> 받아쓰기 -> 명령 실행/Claude 대답 -> 대화 이어듣기 -> 종료."""
from __future__ import annotations

import csv
import json
import re
import logging
import os
import queue
import threading
import time
from datetime import datetime

import actions
import addressed
import aec
import app_finder
import computer_agent
import confirm_reply
import correct
import heard_log
import history
import live_vocab
import low_conf
import kakao
import learned as learned_store
import notify
import quiet
import recipes
import followup
import refers
import screen_ask
import screen_control as sc
import stt_bench
import supertonic_tts
import voice_learn
import win_track
from audio import Listener, Segment
from brain import Brain
import commands
from commands import Intent, parse, play_ask
from config import data_dir, load_settings, models_dir, save_settings
from korean_time import parse_reminder, say_duration, say_repeat, say_time
from reminders import Reminders
from stt import WhisperSTT
from stt_deepgram import DeepgramSTT
from commands import _has as _has_word  # noqa: E402
from text_utils import correction_rest, find_wake, flipped_to_yes, has_end_phrase, is_hold, is_no, is_yes, normalize, similarity, strip_ai_tags, wants_send


def _go_ahead(text: str) -> bool:
    """'지금 적용해', '지워 줘'처럼 하라는 말인지 — '지금 말고 나중에', '지우지 마', '잠깐만'이면 아님."""
    return not is_no(text) and not is_hold(text) and not re.search(r"말고|말구", normalize(text))

from tts import Speaker

log = logging.getLogger("assistant")

BUILTIN_DESC = ("유튜브 켜기·검색, 게임/프로그램 켜기, 저장(Ctrl+S), 컴퓨터 끄기·재시작·절전·잠금, "
                "알림·타이머, 볼륨 조절, 음악 다음 곡/일시정지, 캡처, 구글·네이버 검색, 시간·날짜 알려주기, "
                "새 음성 명령 배우기, 화면을 보면서 마우스·키보드로 직접 조작하기(한 번 성공한 순서는 기억), "
                "창 닫기·전환·최소화·최대화·바탕화면, 브라우저 속 유튜브 탭만 닫기, 윈도우 설정 화면 열기, "
                "폴더·방금 받은 파일 열기, 복사한 글 읽기·요약, 커서 자리에 글 입력, 휴지통 비우기(확인 후), "
                "날씨·코인 시세·환율·뉴스 검색해서 대답, 사진 띄우기, 카톡·메일 초안, 화면 보고 답하기")


# Vosk(빠른 인식) 결과만으로 바로 실행해도 되는 명령. 검색어·알림 내용처럼 글자가 정확해야 하는
# 명령은 Whisper 로 한 번 더 확인합니다.
FAST_INTENTS = {"hotkey", "volume", "media", "time", "date", "reminder_list", "reminder_cancel", "talk_style", "reminder_extend", "reminder_move", "reminder_again",
                "game_choose", "open_app", "open_site", "power", "learned", "ui", "image_close"}

# 말하는 도중 "클로드, 그만" 할 때 '그만' 자리에 오는 말
# 말하는 도중 '응·그래' 같은 맞장구는 끼어들기가 아님 (계속 말함)
BACKCHANNEL = {"응", "웅", "어", "어어", "음", "음음", "네", "넹", "예", "그래", "그렇구나", "그치", "맞아", "맞네", "오", "오오",
               "아하", "아", "헐", "대박", "진짜", "ㅇㅇ", "ㅇㅋ", "오케이", "okay", "ok", "좋아", "그렇지", "그래그래", "응응"}
# 고쳐 말하려는 말 ('아니 그게 아니라', '그거 말고') -> 하던 말을 멈추고 들음 (끝내지는 않음)
REDIRECT_1 = {"아니", "아니야", "아니요", "아냐", "아닌데", "아니아니", "아니라고"}
REDIRECT_2 = {"그게아니라", "그게아니고", "그거말고", "그거아니고", "그거아니라", "그말고", "이거말고", "저거말고", "다른거",
              "잘못들었어", "잘못알아들었어"}
STOP_RE = re.compile(r"^(그만|그만해|그만해요|그만해줘|그만그만|멈춰|멈춰요|멈춰줘|멈춰봐|스톱|스탑|스톱해|스탑해|됐어|됐어요|조용|조용히|조용히해|쉿|닥쳐|잠깐|잠깐만|잠깐만요|잠시만|잠시만요)$")

# 검색·질문은 화면 조작으로 보내지 않음 (AI 가 @computer 를 붙여도)
_ASK_RE = re.compile(r"(검색|찾아|알려|말해|뭐야|뭐예요|누구|언제|어디|왜|어때|얼마|몇|설명|요약|뉴스|날씨|생겼|\?)")



_STEP_WORDS = {"click": "누르는 중", "double_click": "두 번 누르는 중", "right_click": "오른쪽 누르는 중",
               "type": "입력하는 중", "key": "키 누르는 중", "hotkey": "키 누르는 중",
               "scroll": "넘기는 중", "wait": "기다리는 중", "open": "여는 중", "done": "마무리하는 중"}


def progress_line(n, total, label) -> str:
    """긴 작업 진행 표시: '2/5 · 검색창 누르기' 처럼 짧게 (노치 한 줄)."""
    label = str(label or "").strip()
    label = _STEP_WORDS.get(label, label) or "하는 중"
    if len(label) > 22:
        label = label[:21] + "…"
    try:
        n = int(n or 0)
        total = int(total or 0)
    except (TypeError, ValueError):
        n = total = 0
    if n and total:
        return f"{n}/{total} · {label}"
    if n:
        return f"{n}단계 · {label}"
    return label

class NullUI:
    def show(self, state: str, user_text: str = "", reply: str = "") -> None: ...
    def hide(self) -> None: ...
    def set_level(self, level: float) -> None: ...
    def set_mode(self, mode: str) -> None: ...
    def show_images(self, images, caption: str = "", seconds: float = 15) -> None: ...
    def close_images(self) -> None: ...


# 할 일 고르는 AI 가 실패해도 규칙대로 해도 되는 것 (다시 틀기·재생 조작처럼 뜻이 분명하고 되돌릴 수 있는 것)
RULE_OK_WITHOUT_AI = ("recall", "again", "media", "volume", "memo_read", "memo_add", "time", "date", "undo")

CORRECTABLE_PENDING = ("app_confirm", "steam_store", "game_choose", "youtube_ask", "youtube_next", "reminder_ask",
                       "propose_learn", "name_confirm")

# 창을 새로 열 수 있는 일: 하기 전에 떠 있던 창을 찍어 두고, 새로 생긴 창을 '비서가 연 창'으로 기억
OPENING_KINDS = {"youtube", "open_app", "open_site", "search", "shop", "open_folder", "open_recent_download"}
# '새 창으로' 처럼 일부러 하나 더 열어 달라는 말
NEW_WINDOW_WORDS = re.compile(r"(새\s*창|새로\s*(?:하나|켜|열어)|하나\s*더|또\s*(?:하나|켜|열어)|따로\s*(?:켜|열어)|두\s*개)")
# '잘못 틀어진 것만 닫아줘', '방금 연 거 닫아', '새로 뜬 창 꺼' — 비서가 방금 연 창 하나만
RECENT_CLOSE = re.compile(
    r"(잘못|방금|아까|새로|나중에|마지막(?:에|으로)?|두\s*번째|늦게|막|실수로|엉뚱하게|엉뚱한)\s*"
    r"(?:틀어진|틀어\s*진|튼|틀은|틀었던|열린|연|열었던|켜진|켠|켰던|뜬|생긴|나온|띄운|들어온)?\s*"
    r"(?:(?:유튜브|영상|동영상|창|탭|거|것|애|놈|화면)\s*)*(?:만|하나만|하나)?\s*(?:좀\s*)?"
    r"(?:닫아|꺼|없애|종료|치워)")
ALL_WORDS = re.compile(r"(?:^|\s)(다|전부|모두|싹|싹\s*다|몽땅|둘\s*다|셋\s*다|세\s*개\s*다|두\s*개\s*다)(?:\s|$)")


def _deepgram_key() -> str:
    try:
        import fallback_ai
        return fallback_ai.api_key("DEEPGRAM_API_KEY")
    except Exception:  # noqa: BLE001
        return ""


def _say_delay(sec: int) -> str:
    h, m = divmod(int(sec) // 60, 60)
    return (f"{h}시간" if h else "") + (" " if h and m else "") + (f"{m}분" if m else "") or f"{sec}초"


PC_KINDS = {"more", "close_app", "switch_window", "window", "open_settings", "open_folder", "open_recent_download",
            "clipboard_read", "clipboard_ask", "type_text", "hush", "recycle_empty", "undo", "find_file", "repeat", "now_playing", "thanks", "yt_key", "yt_speed", "multi", "monitor_off", "dark_mode", "brightness", "again", "click_text"}


def _iga(word: str) -> str:
    """받침 있으면 '이', 없으면 '가'."""
    c = (word or " ")[-1]
    if "가" <= c <= "힣":
        return "이" if (ord(c) - 0xAC00) % 28 else "가"
    return "이"


def _euro(word: str) -> str:
    """'일시정지' -> '로', '말귀' -> '로', '유튜브 검색' -> '으로' (받침 있으면 '으로', ㄹ받침은 '로')."""
    ch = (word or " ").strip()[-1:] or " "
    if "가" <= ch <= "힣":
        jong = (ord(ch) - 0xAC00) % 28
        return "로" if jong in (0, 8) else "으로"
    return "로"


def _echo_like(t: str, m: str, need: float = 0.75) -> bool:
    """들린 말이 내 말의 어느 부분과 비슷한지 (끝부분만 다시 들려도 잡음). 앞부분만 보던 것을 문장 전체로."""
    n = len(t)
    if n < 4 or not m:
        return False
    if len(m) <= n + 4:
        return similarity(t, m) >= need
    step = max(1, n // 4)
    for i in range(0, len(m) - n + 1, step):
        if similarity(t, m[i:i + n + 2]) >= need:
            return True
    return similarity(t, m[-(n + 2):]) >= need


class Assistant:
    def __init__(self, ui=None, settings: dict | None = None, start_audio: bool = True):
        self.settings = settings or load_settings()
        # 듣기 값 자동 맞춤 (민감도·말 끝 시간·호출어 기준을 쓰면서 스스로 맞춤). 끄면 설정 창 값 그대로.
        self.tune = None
        if self.settings.get("auto_tune", True):
            try:
                import autotune
                self.tune = autotune.AutoTune()
                log.info("듣기 값 자동 맞춤 켬: %s", self.tune.summary())
            except Exception:  # noqa: BLE001
                log.exception("듣기 값 자동 맞춤을 못 켬, 설정 값 그대로 씀")
        self.ui = ui or NullUI()
        actions.set_extra_sites(self.settings.get("sites"))
        actions.prefer_youtube_app = bool(self.settings.get("youtube_app", True))
        import talk_style
        self.speaker = Speaker(self.settings.get("tts_voice", "ko-KR-SunHiNeural"),
                               talk_style.rate(self.settings.get("tts_rate", "+10%")),
                               float(self.settings.get("tts_volume", 0.6)),
                               self.settings.get("tts_pitch", "+0Hz"))
        self.speaker.on_start = self._on_first_sound
        # 고른 목소리 대신 다른 목소리를 쓰게 되면 대답 끝에 한 번만 이유를 알려 줌
        self.speaker.on_fallback = self._notice_later
        self.speaker.record_status = True
        self.speaker.notify_voice = str(self.settings.get("notify_voice", "auto"))
        # 알림 글도 고른 목소리로 (지훈 2026-12-13 "프라이데이로"). "pc" 면 PC 안 목소리로만
        self.speaker.notify_online = str(self.settings.get("notify_mode", "chosen")) != "pc"
        self._timing: dict | None = None
        self._warmed = 0.0
        self.brain = Brain(self.settings, BUILTIN_DESC)
        self.stt = WhisperSTT(self.settings.get("whisper_model", "small")) \
            if self.settings.get("stt_engine", "whisper") == "whisper" else None
        self.cloud: DeepgramSTT | None = None   # Deepgram (키가 있고 켜져 있을 때만 씀, 안 되면 위의 Whisper)
        if self.settings.get("deepgram", True) and self.settings.get("stt_engine", "whisper") != "vosk":
            self.cloud = DeepgramSTT(_deepgram_key, self._stt_terms,
                                     timeout=float(self.settings.get("deepgram_timeout_sec", 3.0)),
                                     on_switch=self._cloud_switched)
        self._terms: tuple[float, list[str]] = (0.0, [])
        actions.reuse_youtube_window = bool(self.settings.get("youtube_reuse_window", True))
        actions.on_app_search = self._click_search_result
        self._notice: str | None = None        # 다음 대답 뒤에 한 번 알려 줄 말
        self._cur_audio: bytes | None = None   # 지금 처리 중인 말의 녹음 (목소리 맞춤 학습용)
        self._last_heard: dict | None = None   # 방금 알아들은 말 (고쳐 말하기 대비)
        self._held_sample: tuple[bytes, str] | None = None
        self.reminders = Reminders(self._on_reminder)
        self.awake_until = 0.0
        self.pending: dict | None = None
        self.bench: stt_bench.Session | None = None
        self.agent: computer_agent.Agent | None = None   # 화면 조작 중이면 여기 있음
        self._agent_q: dict | None = None                  # 화면 조작 중 "진행할까요?" 대답 기다림
        self._last_activity = time.time()
        self._barge_at = 0.0                   # 말하는 도중 말로 멈춘 시각
        self._fg_at_wake: dict | None = None   # '클로드' 부를 때 앞에 있던 창 (화면 보고 답하기용)
        self.request_update_restart = None   # main.py 가 연결 (launcher 아래에서만)
        # 알림 읽어 주기 (윈도우 알림 기록 복사본 + 카톡 알림 팝업 화면만 읽음, 카톡 창은 건드리지 않음)
        self.notes = notify.Watcher(self.settings, self._on_note)
        self.game = quiet.GameMode(self.settings, known_games=self._known_game_paths)
        self._note_q: list = []              # 대화 중에 온 알림 (끝나면 읽음)
        self._note_lock = threading.Lock()
        self._q: queue.Queue[Segment] = queue.Queue()
        self._stop = threading.Event()
        self.listener: Listener | None = None
        self.start_audio = start_audio
        self.paused = False
        # 부탁을 처리하는 동안은 노치를 숨기거나 대화를 끝내지 않음 ('잠시만요' 하고 사라지지 않게)
        self._working = False
        self._work_started = 0.0
        self._work_warned = 0
        self.aec = None                      # 메아리 제거기 (부품이 설치돼 있을 때만)

    # ------------------------------------------------------------ 시작/정지
    def start(self) -> None:
        self.reminders.start()
        if self.stt:
            threading.Thread(target=self.stt.load, daemon=True, name="whisper-load").start()
        threading.Thread(target=actions.youtube_app_cmd, daemon=True, name="yt-app").start()   # 유튜브 앱 미리 찾기
        threading.Thread(target=self.speaker.warm,
                         args=([self.settings.get("wake_reply", "네"), "저장했어요", "네, 들어갈게요",
                                "정말 컴퓨터를 끌까요?", "취소했어요", "알겠어요.", "네", "그대로 둘게요.", "멈출게요.",
                                "멈췄어요.", "유튜브 앞으로 가져왔어요.", "유튜브 열었어요.",
                                self.settings.get("filler_phrase") or "잠시만요"],), daemon=True).start()
        if self.start_audio:
            model = models_dir() / "vosk-model-small-ko-0.22"
            auto = self.tune is not None
            self.listener = Listener(str(model), self._q.put, self._on_partial,
                                     device=self.settings.get("mic_device"), is_muted=self._muted,
                                     end_silence=0.8 if auto else float(self.settings.get("end_silence_sec", 0.8)),
                                     on_barge=self._on_barge,
                                     sensitivity=float(self.settings.get("mic_sensitivity", 0.6)),
                                     want_all=lambda: self.awake,
                                     wake_words=self._wake_words(),
                                     more_silence=1.4 if auto else float(self.settings.get("more_silence_sec", 1.4)),
                                     speech_gate=bool(self.settings.get("silero_vad", True)),
                                     tune=self.tune)
            self.listener.start()
            self._setup_aec()
            self._setup_supertonic()
            app_finder.set_curseforge_dir(self.settings.get("curseforge_instances_dir"))
            app_finder.start_background()  # 설치된 프로그램·게임 목록을 스스로 모음
        threading.Thread(target=self._worker, daemon=True, name="worker").start()
        threading.Thread(target=self._watch_timeout, daemon=True, name="timeout").start()
        threading.Thread(target=self._feed_level, daemon=True, name="level").start()
        self._prewarm_ai()
        def _icons():
            try:
                import install_tools
                if install_tools.refresh_icons_if_needed():
                    log.info("앱 아이콘을 새 그림(빛 실)으로 바꿈")
            except Exception:  # noqa: BLE001
                log.exception("앱 아이콘을 바꾸지 못함")
        threading.Thread(target=_icons, daemon=True, name="icons").start()
        try:
            import health
            health.start()   # 속도·연결 상태를 PC 안 logs\\health.json 에 숫자로만 남김
        except Exception:  # noqa: BLE001
            log.exception("상태 기록을 시작하지 못함")
        try:
            import shared_context
            shared_context.start(self.settings)
        except Exception:  # noqa: BLE001
            log.exception("공용 메모·일정 읽기를 시작하지 못함")
        if self.start_audio:
            try:
                import phone_inbox
                phone_inbox.start(self, self.settings)   # 휴대폰 비서 페이지가 구글 문서에 적은 부탁 (읽기만)
            except Exception:  # noqa: BLE001
                log.exception("휴대폰 부탁 받기를 시작하지 못함")
        if self.start_audio:
            self.notes.start()
        self.gestures = None
        if self.settings.get("webcam_gestures"):
            from vision import GestureWatcher
            self.gestures = GestureWatcher(self.on_gesture, models_dir() / "vision",
                                           camera=int(self.settings.get("webcam_index", 0)))
            if not self.gestures.start():
                self.gestures = None
        log.info("비서 시작")

    def stop(self) -> None:
        self._stop.set()
        self.reminders.stop()
        if getattr(self, "gestures", None):
            self.gestures.stop()
        self.speaker.stop()
        if self.listener:
            self.listener.stop()
        if self.aec:
            self.aec.stop()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if self.listener:
            (self.listener.paused.set if paused else self.listener.paused.clear)()
        if paused:
            self.stop_everything("잠시 쉬기")

    def _muted(self) -> bool:
        """내 말 소리가 마이크로 다시 들어올 수 있는 동안은 보통 문장으로 듣지 않음.
        헤드셋이거나 메아리 제거 중이면 스피커 소리가 마이크에 안 들어오니: 말 끝 0.4초 꼬리를 두지 않고,
        '클로드' 부른 뒤 짧게 하는 '네' 동안에도 들음 ('네' 위에 겹쳐 시작한 '유튜브 꺼'의 첫 음절이 잘리지 않게)."""
        sp = self.speaker
        clean = self._no_echo()
        if sp.speaking.is_set():
            if clean and self._ack_only(getattr(sp, "current", "")):
                return False
            return True
        return (time.time() - sp.last_spoke_end) < (0.0 if clean else 0.4)

    def _ack_only(self, text: str) -> bool:
        t = normalize(text or "").strip(" .?!~")
        return bool(t) and t in {normalize(self.settings.get("wake_reply", "네")).strip(" .?!~"), "네", "예", "응"}

    def _no_echo(self) -> bool:
        """헤드셋·메아리 제거 여부 (마이크 한 조각마다 불리므로 3초 동안 기억)."""
        now = time.time()
        at, val = getattr(self, "_no_echo_cache", (0.0, False))
        if now - at < 3.0:
            return val
        try:
            val = bool(self._headset() or self._aec_on())
        except Exception:  # noqa: BLE001
            val = False
        self._no_echo_cache = (now, val)
        return val

    @property
    def awake(self) -> bool:
        return time.time() < self.awake_until

    def _wake_words(self):
        return self.settings.get("wake_words") or ["클로드"]

    def _threshold(self):
        tune = getattr(self, "tune", None)
        if tune is not None:
            return tune.wake_confirm_threshold(0.75)   # 자동: 놓치면 조금 너그럽게, 잘못 깨면 조금 엄격하게
        return float(self.settings.get("wake_sensitivity", 0.75))

    # ------------------------------------------------------------ 웹캠 손동작 등 다른 입력
    def on_gesture(self, action: str) -> None:
        """vision.py 같은 추가 입력 장치가 부르는 곳. 말과 같은 동작을 함."""
        if self.paused:
            return
        if action == "stop":
            self.stop_everything("노치·단축키")
        elif action in ("vol_up", "vol_down"):
            actions.volume("up" if action == "vol_up" else "down")
        elif action == "wake":
            self._extend()
            self.ui.show("listening")

    def _prewarm_ai(self) -> None:
        """Claude Pro(이 PC 의 Claude Code)를 미리 켜 둠: 할 일 고르기용, 대답용."""
        try:
            import intent_ai
            if self.settings.get("intent_ai", True):
                intent_ai.prewarm(self.settings)
            if hasattr(self.brain, "prewarm"):
                self.brain.prewarm()
        except Exception:  # noqa: BLE001
            log.debug("미리 켜 두기 실패", exc_info=True)

    # ------------------------------------------------------------ 소리 들어옴
    def _on_partial(self, text: str) -> None:
        if self.awake or find_wake(text, self._wake_words(), self._threshold()):
            if not self.awake:
                self._note_window()
                self.ui.show("listening")
            # 말이 끝나기 전에 Claude 연결을 미리 열어 둠
            if time.time() - self._warmed > 20:
                self._warmed = time.time()
                self.brain.warm() if hasattr(self.brain, "warm") else None
                self._prewarm_ai()

    # ------------------------------------------------------------ 말하는 도중 끼어들기
    @staticmethod
    def _is_stop(words: str) -> bool:
        return bool(STOP_RE.match(normalize(words).replace(" ", "")))

    def _on_barge(self, text: str, ratio: float) -> None:
        """비서가 말하는 동안 들린 말. '클로드' -> 멈추고 듣기, '클로드 그만' -> 멈추고 끝.
        스피커에서 나온 비서 목소리를 사람 말로 착각하지 않게:
        - 사람 목소리가 말하는 소리보다 확실히 커야 하고 (ratio)
        - 지금 읽는 문장에 같은 말이 있으면 무시."""
        if self.paused or not self.settings.get("barge_in", True):
            return
        toks = normalize(text).split()
        if not toks:
            return
        cur = normalize(self.speaker.current or "")
        cur_flat = cur.replace(" ", "")
        tail = " ".join(toks[-4:])
        w = find_wake(tail, self._wake_words(), max(self._threshold(), 0.8))
        if w and ratio >= float(self.settings.get("barge_wake_ratio", 1.3)) \
                and not find_wake(cur, self._wake_words(), 0.7):
            rest = w[0].strip()
            self._barge(text, end=bool(rest) and self._is_stop(rest))
            return
        mode = self.settings.get("barge_stop_word", "auto")
        if mode is False or mode == "off" or (mode == "auto" and not (self._headset() or self._aec_on())):
            return   # 스피커로 들을 땐 '그만'만으로는 안 멈춤 (비서 자기 목소리 착각 방지)
        if ratio < float(self.settings.get("barge_stop_ratio", 2.0)):
            return
        for n in (1, 2):
            last = " ".join(toks[-n:])
            if len(toks) >= n and self._is_stop(last) and last.replace(" ", "") not in cur_flat:
                self._barge(text, end=True)
                return
        # 사람끼리 이야기하는 중이면 친구의 '아니'에 멈추지 않음 ('그만'·'클로드'는 그대로)
        # 단, 방금 '클로드'라고 직접 부른 차례면 '아니 그거 말고 ○○'는 나한테 한 말
        g = self._gate()
        hit = "" if g.chatter() and not g.called_recently() else self._redirect_in(toks[-4:], cur_flat)
        if hit:
            log.info("고쳐 말하려는 것 같아 하던 말 멈춤: %r", hit)
            self._barge(text, end=False)
            return
        # 말하는 도중 분명한 짧은 명령('볼륨 줄여', '다음', '유튜브 꺼')을 끼어들어 말하면 멈추고 그 명령을 함
        if g.chatter() and not g.called_recently():
            return
        cmd = self._barge_command(toks, cur_flat)
        if cmd is not None:
            log.info("말하는 중 끼어든 명령: %r -> %s", " ".join(toks), cmd.kind)
            self._barge(text, end=False)
            self._barge_cmd = (normalize(" ".join(toks)).replace(" ", ""), time.time())
            self._run_fast(cmd, " ".join(toks))

    BARGE_KINDS = {"volume", "media", "yt_key", "yt_speed", "close_app", "switch_window", "window", "hush"}

    def _barge_command(self, toks: list[str], cur_flat: str):
        """끝 몇 낱말이 그 자체로 분명한 짧은 명령이면 그 할 일 (지금 읽는 문장 속 말·맞장구는 아님)."""
        for n in (4, 3, 2):
            part = [t for t in toks[-n:] if t not in BACKCHANNEL]
            if len(part) < 2:
                continue
            flat = "".join(part)
            if flat in cur_flat or len(flat) < 3:
                continue
            try:
                it = parse(" ".join(part), learned_store.load())
            except Exception:  # noqa: BLE001
                return None
            if it.kind in self.BARGE_KINDS and (it.kind != "close_app" or it.params.get("name")):
                return it
        return None

    @staticmethod
    def _redirect_in(tail: list[str], cur_flat: str) -> str:
        """끝 몇 낱말에 '아니 그게 아니라' 같은 고쳐 말하기가 있으면 그 말 (맞장구·지금 읽는 문장 속 말은 뺌)."""
        tail = [t for t in tail if t not in BACKCHANNEL]
        for i, t in enumerate(tail):
            two = "".join(tail[i:i + 2])
            for cand in ((two,) if len(tail) > i + 1 else ()) + (t,):
                if (cand in REDIRECT_2 or cand in REDIRECT_1) and cand not in cur_flat:
                    return cand
        return ""

    def _aec_on(self) -> bool:
        """메아리 제거가 지금 스피커 소리를 받아서 지우는 중이면, 헤드셋처럼 '그만'만으로도 멈춰도 안전."""
        ec = self.aec
        try:
            return bool(ec is not None and ec.cancelling())
        except Exception:  # noqa: BLE001
            return False

    def _setup_aec(self) -> None:
        """메아리 제거 켜기. 부품이 없으면 뒤에서 설치하고, 되면 껐다 켜지 않아도 바로 켜짐.
        설치가 안 되면 원래대로 (헤드셋일 때만 '그만' 한 마디로 멈춤)."""
        def ready():
            ec = aec.create()
            if ec is None:
                return
            self.aec = ec
            if self.listener:
                self.listener.aec = ec
            log.info("메아리 제거 켜짐 (스피커로 들을 때도 '그만'으로 멈출 수 있음)")
        try:
            if self.settings.get("echo_cancel", True) is False:
                log.info("메아리 제거 꺼짐 (설정)")
            elif aec.ensure_installed(self.settings, ready):
                ready()
        except Exception:  # noqa: BLE001
            log.exception("메아리 제거 준비 실패 (원래대로 들어요)")

    def _setup_supertonic(self) -> None:
        """Supertonic(PC 안 한국어 목소리 10개)를 처음 한 번 뒤에서 받아 둠. 실패하면 지금 목소리 그대로."""
        def ready():
            supertonic_tts.preload()
            log.info("Supertonic 목소리 준비됨 (설정의 목소리에서 고를 수 있음, 알림도 이 목소리로)")
        try:
            if supertonic_tts.ensure_ready(self.settings, ready):
                ready()
        except Exception:  # noqa: BLE001
            log.exception("Supertonic 준비 실패 (지금 목소리로 계속)")

    @staticmethod
    def _headset() -> bool:
        try:
            import audio as _audio
            return _audio.output_is_headset()
        except Exception:  # noqa: BLE001
            return False

    def _barge(self, text: str, end: bool) -> None:
        now = time.time()
        first = now - self._barge_at > 2.5
        self._barge_at = now
        if end:
            log.info("말로 멈춤: %r", text)
            self.stop_everything("말로 그만")
            return
        if first:
            log.info("말로 멈춤: %r", text)
            self.speaker.interrupt()
            cancel = getattr(self.brain, "cancel", None)
            if cancel is not None:
                cancel.set()
        self._extend()
        self.ui.show("listening")

    def _barge_leftover(self, text: str) -> bool:
        """멈춘 직후 마이크에 남은 '그만'·'클로드 그만' 꼬리는 새 명령으로 보지 않음."""
        if time.time() - self._barge_at > 2.5:
            return False
        w = find_wake(text, self._wake_words(), self._threshold())
        rest = (w[0] if w else text).strip()
        flat = normalize(rest).replace(" ", "")
        # 끼어들어 이미 한 명령의 꼬리('볼륨 줄여' 다시 들림)도 버림 (두 번 하지 않게)
        bc = getattr(self, "_barge_cmd", None)
        if bc and time.time() - bc[1] < 4 and flat and (flat in bc[0] or bc[0] in flat or similarity(flat, bc[0]) >= 0.7):
            return True
        # '아니'·'그거 말고'만 남은 꼬리도 버림 (멈추고 듣는 중이라 바로 이어서 하실 말씀을 기다림)
        return not flat or self._is_stop(rest) or flat in REDIRECT_1 or flat in REDIRECT_2

    # ------------------------------------------------------------ 반응 시간 재기
    def _start_timing(self, seg: Segment, path: str) -> None:
        self._timing = {"voice_end": seg.voice_end or seg.ended, "detected": seg.ended, "path": path,
                        "stt_ms": 0}

    def _on_first_sound(self) -> None:
        t, self._timing = self._timing, None
        if not t:
            return
        now = time.time()
        total = now - t["voice_end"]
        log.info("반응 시간 %.2f초 (말 끝 인식 %.2f초, 받아쓰기 %d ms, 방식 %s)",
                 total, t["detected"] - t["voice_end"], t["stt_ms"], t["path"])
        self.last_latency = total
        try:
            f = data_dir() / "latency.csv"
            new = not f.exists()
            with f.open("a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(["시각", "방식", "말끝인식_초", "받아쓰기_ms", "첫소리까지_초"])
                w.writerow([datetime.now().isoformat(timespec="seconds"), t["path"],
                            round(t["detected"] - t["voice_end"], 2), t["stt_ms"], round(total, 2)])
        except OSError:
            pass

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                seg = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            self._working = True
            self._work_started = time.time()
            self._work_warned = 0
            try:
                self.handle_segment(seg)
            except Exception as e:  # noqa: BLE001
                log.exception("처리 중 오류")
                self.speaker.hush_until = 0.0
                self._say(f"처리하다가 문제가 생겨서 못 했어요({type(e).__name__}). 다시 한 번 말씀해 주세요.")
            finally:
                self._working = False

    def _stt_audio(self, seg: Segment) -> bytes:
        """정확한 받아쓰기에 보낼 소리 (기본: 자동 음량 전 원래 소리, 빠르고 뭉갠 말이 덜 찌그러짐)."""
        if self.settings.get("stt_raw_audio", True) and hasattr(seg, "clean_audio"):
            return seg.clean_audio()
        return seg.audio

    def _transcribe(self, seg: Segment) -> str:
        audio = self._stt_audio(seg)
        self._heard_meta = {"engine": "", "ms": 0, "sec": len(audio or b"") / 32000.0}
        if self.cloud and self.cloud.usable():
            t = time.time()
            text = self.cloud.transcribe(audio)
            self._last_engine = "deepgram" if text else ""
            self._hw().set(getattr(self.cloud, "last_words", None) or [] if text else [])
            if text:
                ms = int((time.time() - t) * 1000)
                self._heard_meta.update(engine="deepgram", ms=ms)
                if self._timing is not None:
                    self._timing["stt_ms"] = ms
                    self._timing["stt"] = "deepgram"
                return text
        self._last_engine = ""
        self._hw().set([])
        if self.stt:
            t = time.time()
            text = self.stt.transcribe(audio)
            ms = int((time.time() - t) * 1000)
            if self._timing is not None:
                self._timing["stt_ms"] = ms
            if text:
                self._heard_meta.update(engine="whisper", ms=ms)
                return text
        self._heard_meta.update(engine="vosk")
        return seg.text

    def _fast_intent(self, text: str) -> Intent | None:
        """Vosk 글자만으로 확실한 명령이면 Whisper 를 건너뛰고 바로 실행 (빠른 길)."""
        if not normalize(text) or self.pending:
            return None
        if has_end_phrase(text, self.settings.get("end_phrases", [])):
            return Intent("end", {})
        intent = parse(text, learned_store.load())
        if intent.kind not in FAST_INTENTS:
            # Vosk 는 '저장 해 줘'처럼 띄어 쓰므로 붙여서 한 번 더 봄
            intent = parse(text.replace(" ", ""), learned_store.load())
            if intent.kind not in FAST_INTENTS:
                return None
        if intent.kind == "open_app" and not actions.find_app(intent.params.get("name", ""),
                                                               self.settings.get("apps", [])) \
                and not actions.site_url(intent.params.get("name", "")):
            return None
        return intent

    def _still_talking(self, within: float = 0.35) -> bool:
        """'클로드' 하고 바로 이어서 말하는 중인지 (그럴 땐 '네' 하고 끼어들지 않음)."""
        if not self.listener:
            return False
        time.sleep(within)
        return (time.time() - self.listener.last_voice) < within

    def handle_segment(self, seg: Segment) -> None:
        if self.paused:
            return
        if self._barge_leftover(seg.text):
            return
        self.speaker.hush_until = 0.0
        if self.bench and not self.bench.running:
            self._bench_segment(seg)
            return
        if self.agent:
            self._agent_segment(seg)
            return
        self._alt_heard = (time.time(), seg.text or "")
        if not self.awake:
            w = find_wake(seg.text, self._wake_words(), self._threshold())
            if not w and getattr(seg, "wake_hit", False):
                w = self._wake_rescue(seg)
            if w and addressed.wake_mention(seg.text, self._wake_words()):
                log.info("'클로드' 이야기를 한 것 같아 부른 걸로 안 침: %r", seg.text)
                w = None
            if not w:
                if normalize(seg.text):
                    self._gate().note_ambient()
                if getattr(self, "tune", None) is not None and find_wake(seg.text, self._wake_words(),
                                                                         self._threshold() - 0.12):
                    self.tune.near_miss()
                self._hide() if not self.pending else None
                return
            if getattr(self, "tune", None) is not None:
                self.tune.woke()
            self._note_window()
            self.ui.show("listening")
            self._extend()
            self._follow_turns = 0
            self._turn_done_at = time.time()
            self._gate().called()
            # 느슨한 귀가 '클로버'·'블로그'를 호출어로 잡았으면 빠른 명령으로 바로 하지 않고 정확한 받아쓰기로 확인
            fast = self._fast_intent(w[0]) if self._vosk_sure(seg) and not addressed.hard_negative(
                seg.text, self._wake_words()) else None
            if fast:
                self._start_timing(seg, "빠른 명령")
                log.info("호출+빠른 명령: vosk=%r -> %s", seg.text, fast.kind)
                self._cur_audio = None
                self._run_fast(fast, w[0])
                return
            self._start_timing(seg, "호출+받아쓰기")
            text = self._transcribe(seg)
            if self._false_wake(seg, text):
                return
            if addressed.wake_mention(text, self._wake_words()) or addressed.hard_negative(text, self._wake_words()):
                log.info("'클로드' 이야기를 한 것 같아 무시: %r", text)
                self._timing = None
                self.awake_until = 0
                self._hide() if not self.pending else None
                return
            w2 = find_wake(text, self._wake_words(), 0.7 if not getattr(seg, "wake_hit", False) else 0.6)
            if w2:
                command = w2[0]
            elif not w[0]:
                command = ""
            else:
                command = text  # Whisper 가 호출어를 빼고 적은 경우
            log.info("호출됨: vosk=%r whisper=%r -> %r", seg.text, text, command)
            self._turn_done_at = time.time()    # '클로드' 하고 잠깐 쉬었다 말해도 나한테 한 말
            self._gate().addressed_now()
            self._gate().called()
            if command:
                self._gate().woke_with(command)
            if not command or similarity(normalize(command), "클로드") > 0.7:
                self._timing = None
                if self._still_talking():
                    self.ui.show("listening")  # 이어서 말하는 중이면 끼어들지 않고 계속 들음
                else:
                    self.ui.show("listening", reply=self.settings.get("wake_reply", "네"))
                    self._say(self.settings.get("wake_reply", "네"), keep_ui="listening")
                self._extend()
                return
            self._cur_audio = seg.audio
            self._hand_off(command, follow_up=False)
        else:
            self._prev_awake_until = self.awake_until
            self._extend()
            w = find_wake(seg.text, self._wake_words(), 0.7)
            if w and addressed.wake_mention(seg.text, self._wake_words()):
                w = None
            fast = self._fast_intent(w[0] if w and w[0] else seg.text) if self._vosk_sure(seg) else None
            if fast and not w and not self._addressed(seg.text, command=True)[0]:
                fast = None     # 호출어 없이 들린 말은 나한테 한 말일 때만 바로 실행 (정확한 받아쓰기로 한 번 더 봄)
            if fast:
                self._start_timing(seg, "빠른 명령")
                log.info("이어듣기 빠른 명령: %r -> %s", seg.text, fast.kind)
                self._cur_audio = None
                self._run_fast(fast, seg.text)
                return
            self.ui.show("thinking")
            self._start_timing(seg, "받아쓰기")
            text = self._transcribe(seg)
            w = find_wake(text, self._wake_words(), 0.7)
            if w and (addressed.wake_mention(text, self._wake_words()) or addressed.hard_negative(text, self._wake_words())):
                w = None
            if w:
                text = w[0] or text
            log.info("이어듣기: %r", text)
            if not normalize(text):
                self._timing = None
                self._undo_extend()
                return
            if not w and self._follow_up_blocked(text):
                self._timing = None
                return
            if not w:
                ok, why = self._addressed(text)
                if not ok:
                    self._not_for_me(text, why)
                    return
            else:
                self._gate().addressed_now()
                self._gate().called()
                self._gate().woke_with(text)
            self._cur_audio = seg.audio
            self._follow_turns = getattr(self, "_follow_turns", 0) + (0 if w else 1)
            self._hand_off(text, follow_up=not bool(w))

    # ------------------------------------------------------------ 나한테 한 말인지 (옆 사람과 대화할 때 조용히)
    def _gate(self) -> "addressed.Gate":
        g = getattr(self, "_addr_gate", None)
        if g is None:
            try:
                path = data_dir() / "addressed.json"
            except Exception:  # noqa: BLE001
                path = None
            g = self._addr_gate = addressed.Gate(path)
        return g

    def _addressed(self, text: str, command: bool | None = None) -> tuple[bool, str]:
        """호출어 없이 들린 말이 나한테 한 말인지 (이어듣기 중)."""
        if not self.settings.get("addressed_check", True):
            return True, "끔"
        if command is None:
            try:
                command = parse(text, learned_store.load()).kind != "chat"
            except Exception:  # noqa: BLE001
                command = False
        sp_end = float(getattr(self.speaker, "last_spoke_end", 0.0) or 0.0)
        since = time.time() - max(sp_end, float(getattr(self, "_turn_done_at", 0.0) or 0.0))
        speaking = getattr(self.speaker, "speaking", None)
        if speaking is not None and speaking.is_set():
            since = 0.0
        asked = addressed.asked_question(getattr(self, "_last_reply", "") or "")
        return self._gate().decide(text, since, asked, bool(self.pending), bool(command))

    def _not_for_me(self, text: str, why: str) -> None:
        """나한테 한 말이 아님: 대답하지 않고, 그 말 때문에 늘린 대화 시간도 되돌림.
        사람끼리 이야기하는 게 잡히면 이어듣기를 닫음 (다시 '클로드'라고 부르면 대답)."""
        log.info("나한테 한 말이 아닌 것 같아 조용히 넘김(%s): %r", why, text)
        self._timing = None
        self._heard_meta = None
        self._undo_extend()
        if self._gate().note_other(text):
            self._end_conversation(silent=True)
        elif not self.pending:
            self.ui.show("listening")

    def _alt_text(self, text: str = "") -> str:
        """방금 문장을 Vosk 가 들은 모양 (10초 안, 정확한 받아쓰기와 꽤 다를 때만 AI 에 같이 보냄)."""
        at, t = getattr(self, "_alt_heard", (0.0, ""))
        if time.time() - at >= 10 or not t:
            return ""
        w = find_wake(t, self._wake_words(), 0.7)
        t = (w[0] if w else t).strip()
        a, b = normalize(t).replace(" ", ""), normalize(text).replace(" ", "")
        if not a or a == b or (b and a in b) or similarity(a, b) >= 0.9:
            return ""
        return t

    # ------------------------------------------------------------ 잘못 깨어남·혼자 계속 대답하기 막기
    def _false_wake(self, seg: Segment, text: str) -> bool:
        """Vosk 는 '클로드'를 들었다는데, 정확한 받아쓰기(Deepgram)에는 호출어가 전혀 없으면 잘못 깨어난 것.

        (영상 속 '클라우드' 같은 말에 혼자 대답하던 문제) 소리 없이 노치만 닫음."""
        if not self.settings.get("wake_confirm", True) or getattr(self, "_last_engine", "") != "deepgram":
            return False
        if not normalize(text):
            return False
        thr = float(self.settings.get("wake_confirm_threshold", 0.75))
        if getattr(self, "tune", None) is not None:
            thr = self.tune.wake_confirm_threshold(0.75)
        if find_wake(text, self._wake_words(), thr, loose=False):
            return False
        log.info("잘못 깨어난 것 같아 무시: vosk=%r 받아쓰기=%r", seg.text, text)
        if getattr(self, "tune", None) is not None:
            self.tune.false_wake()
        self._timing = None
        self.awake_until = 0
        self._hide() if not self.pending else None
        return True

    def _undo_extend(self) -> None:
        """방금 들린 소리 때문에 늘린 대화 시간을 되돌림 (나한테 한 말이 아닐 때)."""
        prev = getattr(self, "_prev_awake_until", None)
        if prev is not None:
            self.awake_until = min(self.awake_until, prev)

    def _is_echo(self, text: str) -> bool:
        """방금 내가 한 말이 스피커에서 다시 마이크로 들어온 것인지 (내 말에 내가 대답하던 문제)."""
        mine = normalize(getattr(self, "_last_reply", "") or "").replace(" ", "")
        cur = normalize(self.speaker.current or "").replace(" ", "")
        t = normalize(text).replace(" ", "")
        if len(t) < 4:
            return False
        for m in (mine, cur):
            if m and (t in m or _echo_like(t, m)):
                return True
        return False

    def _follow_up_blocked(self, text: str) -> bool:
        """호출어 없이 들은 말을 대답하지 않고 넘길지. 넘기면 대화 시간을 늘리지 않음."""
        why = ""
        since = time.time() - (self.speaker.last_spoke_end or 0)
        if self._is_echo(text):
            why = "내 목소리가 다시 들어온 것"
        elif getattr(self, "_follow_turns", 0) >= int(self.settings.get("follow_up_max_turns", 6)):
            why = "호출어 없이 여러 번 이어져서 (다시 '클로드'로 불러 주세요)"
        elif since > float(self.settings.get("media_follow_sec", 8)) and self._media_on():
            why = "영상·음악이 나오는 중이고 내 대답 뒤 한참 지나서"
        if not why:
            return False
        log.info("이어듣기 넘김(%s): %r", why, text)
        self._undo_extend()
        if "여러 번" in why:
            self._end_conversation(silent=True)
        return True

    def _media_on(self) -> bool:
        try:
            return bool(winctl.now_playing())
        except Exception:  # noqa: BLE001
            return False

    def stop_everything(self, why: str = "") -> None:
        """무엇을 하든 바로 멈춤: 말하기, 대답 만들기, 화면 조작, 기다리던 질문, 이어듣기.

        (노치 누르기·단축키·트레이 메뉴·'클로드 그만' 모두 이걸 부름. 강제 종료할 일이 없게)"""
        log.info("모두 멈춤%s", f" ({why})" if why else "")
        with self._frag_lock():
            frag, self._frag = getattr(self, "_frag", None), None
        if frag:
            frag[2].cancel()          # 들고 있던 끊긴 말 조각도 버림
        self.speaker.hush_until = time.time() + 3.0
        f = getattr(self.speaker, "interrupt", None) or getattr(self.speaker, "stop", None)
        try:
            if f:
                f()
        except Exception:  # noqa: BLE001
            pass
        cancel = getattr(self.brain, "cancel", None)
        if cancel is not None:
            cancel.set()
        ag = self.agent
        try:
            if ag is not None and getattr(ag, "stop", None) is not None:
                ag.stop.set()
        except Exception:  # noqa: BLE001
            pass
        self.pending = None
        self._follow_turns = 0
        self._end_conversation(silent=True, keep_ui=True)
        self._hide(force=True)          # 멈추라고 했으면 노치도 바로 내림

    def _vosk_sure(self, seg: Segment) -> bool:
        """가벼운 Vosk 가 자신 있게 들었을 때만 정확한 받아쓰기를 건너뜀 (발음이 뭉개지면 잘못 실행하던 문제)."""
        need = float(self.settings.get("fast_min_conf", 0.85))
        conf = float(getattr(seg, "conf", 1.0) or 0.0)
        if conf < need:
            log.info("Vosk 가 자신 없게 들음(%.2f): %r -> 정확한 받아쓰기로", conf, seg.text)
            return False
        return True

    def _wake_rescue(self, seg: Segment):
        """Vosk 글자에는 '클로드'가 없지만 호출어 귀가 들었을 때: PC 안 받아쓰기로 한 번 더 확인.

        (확인되기 전에는 소리를 인터넷으로 보내지 않음)"""
        if not self.stt:
            return None
        try:
            text = self.stt.transcribe(self._stt_audio(seg)) or ""
        except Exception:  # noqa: BLE001
            return None
        thr = float(self.settings.get("wake_rescue_threshold", 0.7))
        tune = getattr(self, "tune", None)
        if tune is not None:
            thr = tune.wake_rescue_threshold(0.7)
        w = find_wake(text, self._wake_words(), thr)
        log.info("호출어 귀가 들음: vosk=%r pc=%r -> %s", seg.text, text, "호출" if w else "무시")
        if tune is not None and not w and find_wake(text, self._wake_words(), thr - 0.12):
            tune.near_miss()
        if w:
            self._rescued = text
        return w

    def _run_fast(self, intent: Intent, text: str) -> None:
        self.ui.show("thinking", user_text=text)
        self._note_turn("user", text)
        if intent.kind == "end":
            self._say("네, 들어갈게요.")
            self._end_conversation()
            return
        self.run_intent(intent, text, follow_up=False)
        self._after_reply()

    # ------------------------------------------------------------ 말 처리
    def _refresh_clip_names(self) -> None:
        """잘린 이름 고치기에 쓸 이름: 지금 열린 창의 프로그램·사이트 이름 + 등록한 앱 (창 제목은 쓰지 않음, PC 밖으로 안 나감)."""
        now = time.time()
        if now - getattr(self, "_clip_at", 0.0) < 5.0:
            return
        self._clip_at = now
        names = [str(a.get("name") or "") for a in (self.settings.get("apps") or []) if isinstance(a, dict)]
        try:
            import winctl
            names += winctl.describe_all()
        except Exception:  # noqa: BLE001
            pass
        try:
            commands.set_live_names(names)
        except Exception:  # noqa: BLE001
            log.exception("잘린 이름 목록 갱신 실패")

    def handle_text(self, text: str, follow_up: bool) -> None:
        self._extend()
        self._refresh_clip_names()
        self.ui.show("thinking", user_text=text)
        if has_end_phrase(text, self.settings.get("end_phrases", [])) and not self.pending:
            self._say("네, 들어갈게요.")
            self._end_conversation()
            return
        if self._misheard_cmd(text):
            self._after_reply()
            return
        if self._fix_last(text, follow_up):
            self._after_reply()
            return
        if self.pending and self._handle_pending(text):
            self._after_reply()
            return
        link = getattr(self, "link", None)
        if link is not None and link.server_pending and getattr(self, "_remote", None) is None:
            self._note_turn("user", text)
        if link is not None and link.server_pending and getattr(self, "_remote", None) is None and self._ask_server(text):
            self._after_reply()     # 서버가 되물은 것(예: '언제 알려 드릴까요?')에 대한 대답
            return
        name = live_vocab.teach_request(text)
        if name:
            self._note_turn("user", text)
            new = live_vocab.teach(name)
            self._terms = (0.0, [])     # 다음 말부터 받아쓰기 힌트에 바로 들어가게
            self._say(f"'{name}' 기억했어요. 비슷하게 들려도 {name}{_euro(name)} 알아들을게요." if new
                      else f"'{name}'은 이미 기억하고 있어요.")
            self._after_reply()
            return
        raw = text
        text, intent = self._corrected(text)
        meta, self._heard_meta = getattr(self, "_heard_meta", None) or {}, None
        self._learn_repeat(raw, text, intent)
        if self.settings.get("heard_log", True):
            try:
                heard_log.add(raw, text, self._heard_kind(intent), meta.get("engine", ""), meta.get("ms", 0),
                              meta.get("sec", 0.0))
            except Exception:  # noqa: BLE001
                log.exception("들은 말 기록 실패")
        self._last_heard = {"text": raw, "audio": self._cur_audio, "kind": self._heard_kind(intent),
                            "at": time.time()}
        self._dispatch(text, intent, follow_up)
        self._after_reply()

    # ------------------------------------------------------------ 섞어서 판단
    def _note_turn(self, who: str, said: str) -> None:
        import convo_memory
        turns = getattr(self, "_turns", None)
        if turns is None:
            # 다시 켠 뒤에도 10분 안에 나눈 말은 이어서 (이 PC 안 파일)
            turns = self._turns = [("user" if w == "user" else "me", t) for w, t in convo_memory.recent()][-8:]
        turns.append((who, said))
        del turns[:-8]
        convo_memory.add("user" if who == "user" else "me", said, self.settings)
        link = getattr(self, "link", None)
        if link is not None and getattr(self, "_remote", None) is None and not getattr(self, "_via_server", False) \
                and self.settings.get("remember_history", True):
            link.share_turn(who, said)      # 휴대폰에서도 이어서 대화하게 서버 기록에

    FRAG_HOLD = 3.5      # 말하다 끊긴 조각('유튜브 그…')을 이어 말할 때까지 기다리는 시간

    def _hand_off(self, text: str, follow_up: bool) -> None:
        """받아쓴 말을 처리로 넘김. '유튜브 그…'처럼 끊긴 조각이면 잠깐 들고 있다가 이어 말한 것과 합침."""
        import audio as _audio
        with self._frag_lock():
            frag = getattr(self, "_frag", None)
            self._frag = None
        if frag:
            frag[2].cancel()
            if time.time() - frag[1] <= self.FRAG_HOLD + 1.0:
                text = f"{frag[0]} {text}".strip()
                follow_up = frag[3]
                log.info("끊긴 조각과 이어 붙임: %r", text)
        if not self.pending and _audio.dangling(text) and self.settings.get("join_fragments", True):
            t = threading.Timer(self.FRAG_HOLD, self._frag_timeout)
            t.daemon = True
            with self._frag_lock():
                self._frag = (text, time.time(), t, follow_up)
            log.info("말이 끊긴 것 같아 이어 말씀을 기다림: %r", text)
            self._extend()
            self.ui.show("listening")
            t.start()
            return
        self.handle_text(text, follow_up)

    def _frag_lock(self):
        lk = getattr(self, "_frag_lk", None)
        if lk is None:
            lk = self._frag_lk = threading.Lock()
        return lk

    def _frag_timeout(self) -> None:
        """이어 말이 없으면 들고 있던 조각을 그대로 처리."""
        with self._frag_lock():
            frag = getattr(self, "_frag", None)
            self._frag = None
        if frag:
            log.info("이어 말이 없어 조각만으로 처리: %r", frag[0])
            self.handle_text(frag[0], frag[3])

    def _note_target(self, k: str, p: dict) -> None:
        """방금 다룬 창·앱·영상 ('그거', '아까 그 창'이 가리킬 대상)."""
        name = ""
        if k in ("open_app", "switch_window", "open_site") or (k == "window" and p.get("op") != "close"):
            name = str(p.get("name") or "")
        elif k == "youtube":
            name = "유튜브"
        elif k == "close_app":
            last = getattr(self, "_last_target", None)
            if last and normalize(str(p.get("name") or "")) == normalize(last.get("name", "")):
                self._last_target = None      # 닫은 건 더 가리키지 않음
            return
        if name and not refers.ref_only(name):
            self._last_target = {"name": name, "at": time.time()}

    def _dispatch(self, text: str, intent: Intent, follow_up: bool) -> None:
        """짧고 딱 맞는 말은 규칙대로 바로, 나머지는 AI 가 앞 대화·열린 창을 보고 판단."""
        import commands as _cmds
        import intent_ai
        self._note_turn("user", text)
        nt = normalize(text)
        if RECENT_CLOSE.search(nt) and not re.search(r"(분|초|시간)\s*(?:뒤|후)", nt):
            # '방금 연 거 닫아줘' 같은 말은 기억·대화로 새지 않고 늘 '비서가 연 창 하나만 닫기'로
            self.run_intent(Intent("close_recent", {"name": self._close_name(text)}), text, follow_up)
            return
        # '꺼 꺼'처럼 겹쳐 들어온 짧은 말은 하나로
        one = refers.collapse(text)
        if one != text:
            log.info("겹쳐 들린 짧은 말 하나로: %r -> %r", text, one)
            text, intent = one, parse(one, learned_store.load())
        # '반대로', '두 번 더', '10초 더', '너무 작아' — 방금 한 일에 이어서
        seq = followup.resolve(text, getattr(self, "_last_action", None))
        if seq:
            log.info("방금 한 일에 이은 말: %r -> %s", text, [(i.kind, i.params) for i in seq])
            for it in seq:
                self.run_intent(it, text, follow_up)
            return
        # '그거 꺼', '아까 그 창 위로' — 방금 다룬 대상으로
        ref = refers.resolve(text, intent, getattr(self, "_last_target", None))
        if ref is not None:
            log.info("가리키는 말을 방금 대상으로: %r -> %s %s", text, ref.kind, ref.params)
            self.run_intent(ref, text, follow_up)
            return
        # '멈춰 다음'처럼 짧은 명령 둘이 붙어 들어옴 -> 차례대로
        if intent.kind == "chat":
            store = learned_store.load()
            seq = refers.split_short(text, lambda t: parse(t, store))
            if seq:
                log.info("붙어 들린 짧은 명령 나눔: %r -> %s", text, [i.kind for i in seq])
                for it in seq:
                    self.run_intent(it, text, follow_up)
                return
        sure = intent.kind == "chat" or _cmds.is_sure(text, intent)
        if sure or not self.settings.get("intent_ai", True) or not self.brain.available \
                or getattr(self, "_routing", False) or not intent_ai.ready(self.settings):
            if not sure:
                log.info("섞어서 판단: AI 를 못 써서 규칙대로 (%s)", intent.kind)
            self.run_intent(intent, text, follow_up)
            return
        log.info("섞어서 판단: AI 에게 맡김 %r (규칙 추측 %s %s)", text, intent.kind, intent.params)
        self._ai_first(text, follow_up, intent)

    def _ai_first(self, text: str, follow_up: bool, rule: Intent) -> None:
        import intent_ai
        import winctl
        try:
            recent = history.items()[-3:] if history.enabled(self.settings) else []
        except Exception:  # noqa: BLE001
            recent = []
        apps = [a.get("name", "") for a in self.settings.get("apps", []) if a.get("name")]
        try:
            fg = winctl.describe(winctl.foreground())
            wins = winctl.describe_all()
        except Exception:  # noqa: BLE001
            fg, wins = "", []
        hint = f"{rule.kind} {json.dumps(rule.params, ensure_ascii=False)}" if rule.kind != "chat" else ""
        self._routing = True
        try:
            alt = self._alt_text(text)
            calls = intent_ai.ask(text, self.settings, recent, apps, active=fg or "", windows=wins,
                                  turns=list(getattr(self, "_turns", []))[:-1], hint=hint,
                                  **({"alt": alt} if alt else {}))
            if calls is None:
                q = intent_ai.ask_back(rule.kind, rule.params)
                if rule.kind in RULE_OK_WITHOUT_AI:
                    # 할 일 고르는 AI 가 답을 못 줘도, 되돌릴 수 있고 뜻이 분명한 규칙은 그대로 함
                    log.info("할 일 고르기가 비어서 규칙대로: %s", rule.kind)
                    self.run_intent(rule, text, follow_up)
                elif q:
                    self.pending = {"type": "rule_confirm", "kind": rule.kind, "params": dict(rule.params), "text": text}
                    self._say(q)
                else:
                    # 할 일 고르는 AI 가 답을 못 줬어도 "못 알아들었어요"로 끝내지 않고
                    # 대화 AI(화면 조작까지 할 수 있는)에게 그대로 넘김
                    log.info("할 일 고르기가 비어서 대화 AI 에게 넘김: %r", text)
                    self._chat(text, follow_up)
                return
            steps = intent_ai.to_intents(calls, text)
            if steps is None:
                self._chat(text, follow_up)
            elif not steps:
                self.run_intent(rule, text, follow_up)
            else:
                self._run_ai_steps(steps, text, follow_up)
        finally:
            self._routing = False

    # ------------------------------------------------------------ 목소리 맞춤 학습
    def _heard_kind(self, intent: Intent) -> str:
        if intent.kind == "open_app" and not actions.find_app(intent.params.get("name", ""),
                                                               self.settings.get("apps", [])) \
                and not actions.site_url(intent.params.get("name", "")):
            return "open_app_missing"
        if intent.kind in ("close_app", "switch_window"):
            # '롬 꺼'처럼 닫거나 올릴 창이 아예 없으면 잘못 들었을 가능성: 바로 다시 말한 걸 배울 수 있게 표시
            nm = str(intent.params.get("name") or "")
            try:
                import refers as _refers
                if nm and not _refers.ref_only(nm) and not self._is_yt_name(nm) \
                        and not self._find_close_targets(nm) \
                        and not actions.find_app(nm, self.settings.get("apps", [])):
                    return "window_missing"
            except Exception:  # noqa: BLE001
                pass
        return intent.kind

    def _fix_last(self, text: str, follow_up: bool) -> bool:
        """'아니, 유희왕 마스터 듀얼' 처럼 고쳐 말하면 방금 말을 고쳐서 실행하고, 틀린 말->맞는 말을 기억."""
        if not self.settings.get("voice_learn", True):
            return False
        lh = self._last_heard
        if not lh or time.time() - lh["at"] > 90:
            return False
        if self.pending and self.pending.get("type") not in CORRECTABLE_PENDING:
            return False
        fix = voice_learn.correction_of(text)
        if not fix:
            return False
        self.pending = None
        self._last_heard = None
        # '크롬 말고 엣지' / '그거 말고' 는 잘못 들은 게 아니라 마음을 바꾼 것 -> 배우지 않고 바꿔서 실행
        ch = re.match(r"^(.+?)\s*(?:말고|대신에?|아니고|아니라)\s*(.*)$", fix)
        if ch and ch.group(1).strip() in ("그거", "그것", "이거", "저거", "그게") and ch.group(2).strip():
            # '아니 그거 말고 윤가놈' — 가리키는 말 + 새 말: 방금 말 중 비슷한 부분을 잘못 들은 것으로 보고 바꿈
            nw = re.sub(r"\s*(?:으로|로|이라고|라고)$", "", ch.group(2).strip())
            _m, _pair = voice_learn.merge(lh["text"], nw)
            if _pair:
                fix, ch = nw, None
        if ch:
            old_w, new_w = ch.group(1).strip(), re.sub(r"\s*(?:으로|로)$", "", ch.group(2).strip())
            orig = lh["text"]
            if not new_w:
                self.pending = {"type": "clarify", "orig": orig, "question": "어떤 걸로 할까요?"}
                self._say("어떤 걸로 할까요?")
                return True
            if old_w in orig and old_w not in ("그거", "그것", "이거", "저거"):
                merged = orig.replace(old_w, new_w, 1)
                text2, intent = self._corrected(merged)
                if intent.kind != "chat":
                    log.info("바꿔 말함: %r -> %r", orig, merged)
                    self._last_heard = {"text": merged, "audio": None, "kind": intent.kind, "at": time.time()}
                    self.run_intent(intent, text2, follow_up)
                    return True
            if self._ai_route(f"{orig} (정정: {old_w} 말고 {new_w})", follow_up, force=True):
                return True
            self._chat(f"{orig} -> {old_w} 말고 {new_w}", follow_up)
            return True
        merged, pair = voice_learn.merge(lh["text"], fix)
        new = voice_learn.remember_pair(pair) if pair else False
        log.info("고쳐 말함: %r + %r -> %r (배움 %r)", lh["text"], fix, merged, pair)
        try:
            heard_log.mark_last(meant=merged, why="고쳐 말함")
        except Exception:  # noqa: BLE001
            pass
        if pair:
            self._teach_if_name(pair[1])
            self._keep_sample(lh.get("audio"), merged)
        text2, intent = self._corrected(merged)
        self._last_heard = {"text": merged, "audio": None, "kind": self._heard_kind(intent), "at": time.time()}
        self.run_intent(intent, text2, follow_up)
        if new and not self.pending:
            self._say(f"다음부터 '{pair[1]}'{_euro(pair[1])} 알아들을게요.")
        self._ask_samples()
        return True

    _MISHEARD = re.compile(r"^(?:아니\s*)?(?:방금|아까|지금)?\s*(?:내\s*말\s*)?(?:잘못|잘\s*못|틀리게|엉뚱하게|이상하게)\s*"
                           r"(?:들었|알아들었|알아\s*들었|받아\s*적었|적었|알아먹었)(?:어|네|잖아|다|어요|네요|구나|나\s*봐)?$")

    def _misheard_cmd(self, text: str) -> bool:
        """'방금 잘못 들었어' — 방금 들은 말에 표시하고 다시 말해 달라고 함. 다시 말한 걸로 배우고 실행."""
        t = normalize(text)
        if not self._MISHEARD.match(t):
            return False
        lh = self._last_heard
        try:
            heard_log.mark_last(why="잘못 들었다고 하심")
        except Exception:  # noqa: BLE001
            pass
        self.pending = {"type": "misheard", "orig": (lh or {}).get("text", "")}
        self._say("죄송해요. 뭐라고 하셨는지 한 번만 다시 말씀해 주세요.")
        return True

    def _teach_if_name(self, word: str) -> None:
        """고쳐 말한 말이 명령어가 아니라 이름 같으면 이름 단어장에도 넣음 (다음엔 비슷한 소리도 알아듣게)."""
        w = (word or "").strip()
        if not w or len(w.replace(" ", "")) < 2 or len(w) > 20 or len(w.split()) > 3:
            return
        if w in correct.COMMAND_WORDS or any(c in w for c in ("틀어", "켜", "꺼", "닫", "열어", "찾아", "해줘")):
            return
        try:
            live_vocab.teach(w)
            self._terms = (0.0, [])
        except Exception:  # noqa: BLE001
            log.exception("이름 기억 실패")

    def _names_for_snap(self) -> list[str]:
        extra = self._frequent_names() + self._recent_names()
        extra += [str(c) for c in (self.settings.get("contacts") or {}).keys()] \
            if isinstance(self.settings.get("contacts"), dict) else []
        return live_vocab.gather(extra)

    def _hw(self) -> "low_conf.Heard":
        hw = getattr(self, "_heard_words", None)
        if hw is None:
            hw = self._heard_words = low_conf.Heard()
        return hw

    def _low_conf_ask(self, intent: Intent, text: str) -> bool:
        """받아쓰기가 대상 이름을 자신 없게 들었으면 실행하지 않고 "○○ 맞아요?" (기준은 자동)."""
        words = self._hw().take()
        if not words or not self.settings.get("low_conf_ask", True) or intent.kind not in low_conf.TARGET_KEYS:
            return False
        try:
            names = self._names_for_snap()
            names += [str(a.get("name") or "") for a in (self.settings.get("apps") or []) if isinstance(a, dict)]
            target = low_conf.should_ask(intent.kind, intent.params, words, names)
        except Exception:  # noqa: BLE001
            log.exception("자신감 확인 실패")
            return False
        if not target:
            return False
        key = low_conf.TARGET_KEYS[intent.kind]
        self.pending = {"type": "low_conf", "intent": Intent(intent.kind, dict(intent.params, _conf_ok=True, _named=True)),
                        "heard": target, "key": key, "text": text}
        self._say(f"'{target}' 맞아요?")
        return True

    def _confirm_kind(self, text: str, intent: Intent, key: str) -> tuple[str, str]:
        """되묻기 대답 가르기. '아니 유희왕 틀어줘'처럼 같은 일을 고쳐 말하면 고친 이름으로 봄."""
        store = learned_store.load()
        kind, rest = confirm_reply.classify(text, lambda t: parse(t, store).kind)
        if kind == "yes" and self._alt_disagrees(text):
            log.info("'네'로 들었지만 두 번째 받아쓰기는 아니라고 들음 -> 다시 물음: %r", text)
            return "unsure", ""
        if kind == "new":
            p = parse(rest, store)
            val = str(p.params.get(key) or "").strip()
            if p.kind == intent.kind and val:
                return "fix", val
        return kind, rest

    def _confirm_moved_on(self, rest: str) -> bool:
        """되묻기에 대답 없이 다른 명령을 말함 -> 기다리던 질문은 버리고 그 명령을 함."""
        log.info("되묻기 대신 새 명령 -> 기다림 풀고 새 명령으로: %r", rest)
        self.handle_text(rest, True)
        return True

    def _answer_low_conf(self, pd: dict, text: str) -> bool:
        """'맞아' -> 그대로 / '아니 ○○' -> 고쳐서 하고 기억 / '아니' -> 다시 말해 달라고.
        한 번 맞다고 한 이름은 기억해서 다음엔 묻지 않음. 대답 대신 새 명령이면 그 명령을 함."""
        intent, heard = pd["intent"], pd["heard"]
        kind, rest = self._confirm_kind(text, intent, pd["key"])
        if kind == "":
            rest = (voice_learn.correction_of(text) or "").strip()
            rest = re.sub(r"\s*(?:이?라고|이?야|이에요|예요|요)$", "", rest).strip()
            if not (rest and len(rest) <= 20 and len(rest.split()) <= 3):
                return False
            kind = "fix"
        if kind == "fix" and normalize(rest).replace(" ", "") == normalize(heard).replace(" ", ""):
            kind = "yes"
        if kind == "yes":
            low_conf.feedback(True)
            try:
                live_vocab.teach(heard)          # 맞다고 한 이름: 다음부턴 되묻지 않고 바로 함
            except Exception:  # noqa: BLE001
                log.exception("이름 기억 실패")
            self._terms = (0.0, [])
            self.run_intent(intent, pd["text"], True)
            return True
        if kind == "unsure" and not pd.get("reasked"):   # '아니 맞아' — 섞인 대답: 한 번 더 물음
            pd["reasked"] = True
            self.pending = pd
            self._say("맞아요, 아니에요? 한 번만 더 말씀해 주세요.")
            return True
        if kind == "unsure":
            self._say("알겠어요. 다시 말씀해 주세요.")
            return True
        if kind == "hold":                # '어 잠깐만' — 묻던 걸 버리지 않고 기다림
            self.pending = pd
            self._say("네, 기다릴게요.")
            return True
        if kind == "cancel":
            self._say("알겠어요.")
            return True
        if kind == "no":
            low_conf.feedback(False)
            self._say("네, 다시 한 번 말씀해 주세요.")
            return True
        if kind == "new":
            return self._confirm_moved_on(rest)
        low_conf.feedback(False)
        try:
            voice_learn.remember_pair((heard, rest))      # 교정 기록: 다음엔 이렇게 알아들음
            heard_log.note_fix(heard, rest)
            live_vocab.teach(rest)
        except Exception:  # noqa: BLE001
            log.exception("교정 기록 실패")
        self._terms = (0.0, [])
        params = dict(intent.params)
        params[pd["key"]] = rest
        self.run_intent(Intent(intent.kind, params), pd["text"], True)
        return True

    def _snap_name(self, phrase: str) -> dict | None:
        """말한 이름이 아는 이름(가르친 이름·화면·검색·자주 부른 이름)과 소리가 비슷하면 그 이름으로."""
        if not phrase or not self.settings.get("name_snap", True):
            return None
        try:
            r = live_vocab.snap(phrase, self._names_for_snap())
        except Exception:  # noqa: BLE001
            log.exception("이름 맞추기 실패")
            return None
        if r:
            log.info("이름 맞추기: %r -> %r (%.2f, 확실=%s)", r["heard"], r["name"], r["score"], r["sure"])
        return r

    def _alt_phrase(self, kind: str, key: str, text: str) -> str:
        """방금 말을 Vosk 가 들은 모양에서 같은 일의 이름 부분 ('윤가 놈 틀어줘' -> '윤가 놈'). 없으면 ''."""
        alt = self._alt_text(text)
        if not alt:
            return ""
        try:
            p = parse(alt, learned_store.load())
        except Exception:  # noqa: BLE001
            return ""
        # '윤가 놈 틀어줘'는 규칙으로 앱 열기로 잡혀도 이름 부분은 같음 (찾기·틀기·열기는 한 가족)
        family = {kind, "youtube", "open_app", "search"} if kind in ("youtube", "open_app", "search") else {kind}
        if p.kind not in family:
            return ""
        return str(p.params.get(key) or p.params.get("query") or p.params.get("name") or "").strip()

    def _alt_disagrees(self, text: str) -> bool:
        """'네'로 들었는데 두 번째 받아쓰기는 '아니·잠깐·하지 마'로 들음 -> 하지 말고 다시 물을 때."""
        alt = self._alt_text(text)
        if not alt:
            return False
        try:
            from text_utils import mixed_answer
            return is_no(alt) or is_hold(alt) or mixed_answer(alt)
        except Exception:  # noqa: BLE001
            return False

    def _snap_or_ask(self, kind: str, params: dict, key: str, text: str) -> dict | None:
        """찾기·검색 말 속 이름을 아는 이름에 맞춤. 확실하면 고친 params, 애매하면 되묻고 None."""
        q = params.get(key) or ""
        if params.get("_named") or not q:
            return params
        r = self._snap_name(q)
        # 두 번째 받아쓰기(PC 안 Vosk)도 같이 봄: 1등이 '윤관홍'이어도 2등이 '윤가 놈'이면 아는 이름으로 살림
        alt_q = self._alt_phrase(kind, key, text)
        r2 = self._snap_name(alt_q) if alt_q else None
        if r2 and (not r or r2["name"] != r["name"]) and (not r or not r["sure"]):
            log.info("두 번째 받아쓰기로 이름 찾음: %r -> %r", alt_q, r2["name"])
            r = dict(r2, heard=q, text=q.replace(r2["heard"], r2["name"]) if r2["heard"] in q else r2["name"],
                     sure=False)       # 1등과 다르니 한 번 묻고, '맞아'면 배움
        elif r and r2 and r2["name"] == r["name"] and not r["sure"]:
            log.info("두 받아쓰기가 같은 이름을 가리킴 -> 묻지 않음: %r", r["name"])
            r = dict(r, sure=True)
        if not r:
            return params
        fixed = dict(params, **{key: r["text"], "_named": True})
        if not r["sure"]:
            self.pending = {"type": "name_confirm", "name": r["name"], "heard": r["heard"], "text": text,
                            "intent": Intent(kind, fixed), "orig": Intent(kind, dict(params, _named=True))}
            self._say(f"'{r['name']}' 말씀이세요?")
            return None
        try:
            heard_log.note_fix(r["heard"], r["name"])
        except Exception:  # noqa: BLE001
            pass
        return fixed

    def _learn_repeat(self, raw: str, text: str, intent: Intent) -> None:
        """못 알아들은 뒤 바로 다시 말해서 명령이 됐으면 조용히 배움."""
        lh = self._last_heard
        if not lh or not self.settings.get("voice_learn", True) or time.time() - lh["at"] > 20:
            return
        if lh["kind"] not in ("chat", "reminder_ask", "open_app_missing", "window_missing"):
            return
        if intent.kind in ("chat", "reminder_ask", "empty") or self._heard_kind(intent) in ("open_app_missing",
                                                                                          "window_missing"):
            return
        s = similarity(normalize(lh["text"]), normalize(text))
        same = normalize(lh["text"]).replace(" ", "") == normalize(text).replace(" ", "")
        # 소리가 아주 비슷해도('그롬'/'크롬') 글자가 다르면 배움 — 글자까지 같으면 배울 게 없음
        if s < 0.5 or same or (s >= 0.97 and lh["kind"] not in ("window_missing", "open_app_missing")):
            return
        pair = voice_learn.learn(lh["text"], text)
        try:
            heard_log.mark_last(meant=text, why="다시 말함")
        except Exception:  # noqa: BLE001
            pass
        if pair:
            log.info("다시 말한 것에서 배움: %r -> %r", *pair)
            self._teach_if_name(pair[1])
            self._keep_sample(lh.get("audio"), text)

    def _keep_sample(self, audio: bytes | None, right: str) -> None:
        if not audio:
            return
        ok = self.settings.get("voice_samples")
        if ok is True:
            try:
                voice_learn.save_sample(audio, right)
            except Exception:  # noqa: BLE001
                log.exception("녹음 저장 실패")
        elif ok is None and not self.settings.get("_asked_voice_samples"):
            self._held_sample = (audio, right)

    def _ask_samples(self) -> None:
        if not self._held_sample or self.pending:
            return
        self.settings["_asked_voice_samples"] = True
        try:
            save_settings(self.settings)
        except Exception:  # noqa: BLE001
            log.exception("설정 저장 실패")
        self.pending = {"type": "voice_samples_ok"}
        self._say("고쳐 주신 말은 기억해 둘게요. 잘못 알아들은 녹음도 이 PC 안에만 모아 두면, 나중에 지훈님 "
                  "목소리에 맞게 받아쓰기를 학습시킬 수 있어요. 모아 둘까요?".replace("지훈님", self._user()))

    def _user(self) -> str:
        n = (self.settings.get("user_name") or "").strip()
        return f"{n}님" if n else "사용자님"

    def _stt_terms(self) -> list[str]:
        """Deepgram 에 미리 알려 줄 낱말: 고쳐서 배운 말 > 설치된 앱·게임 > 명령어."""
        at, terms = self._terms
        if time.time() - at < 60 and terms:
            return terms
        words = ["클로드"]
        try:
            words += voice_learn.hint_words(10)
        except Exception:  # noqa: BLE001
            pass
        try:
            words += live_vocab.keyterms(15)    # 가르친 이름 + 유튜브 창·화면·검색에 보인 이름
        except Exception:  # noqa: BLE001
            pass
        # 흔한 낱말은 Deepgram 이 이미 잘 앎 (공식 안내: 흔한 말은 넣지 말 것) -> 이름 위주, 잘 틀리는 명령만 조금
        words += self._recent_names() + self._frequent_names() + list(correct.TRICKY_WORDS) + self._vocab()[:30]
        words = list(dict.fromkeys(w for w in words if w))[:50]   # 겹친 건 빼고, 너무 많으면 효과가 떨어져서 50개까지 (Deepgram 안내 20~50)
        self._terms = (time.time(), words)
        return words

    def _frequent_names(self, limit: int = 12) -> list[str]:
        """자주 부른 이름 (게임·앱·사이트·유튜버·영상 검색어): 두 번 넘게 부른 것만, 많이 부른 순.
        설정할 필요 없이 쓰는 동안 저절로 받아쓰기 힌트가 됨 (기록 남기기를 끄면 안 씀)."""
        if not history.enabled(self.settings):
            return []
        counts: dict[str, int] = {}
        try:
            for d in history.items()[-300:]:
                if not isinstance(d, dict) or d.get("kind") not in ("youtube", "open_app", "open_site", "search",
                                                                     "switch_window", "game_choose"):
                    continue
                q = " ".join(str(d.get("title") or "").split())
                if 2 <= len(q) <= 20 and "/" not in q and "://" not in q:
                    counts[q] = counts.get(q, 0) + 1
        except Exception:  # noqa: BLE001
            return []
        ranked = sorted((n for n, c in counts.items() if c >= 2), key=lambda n: -counts[n])
        return ranked[:limit]

    def _recent_names(self) -> list[str]:
        """최근에 틀었던 영상 제목·찾은 말 (그 영상 다시 같은 이어 말할 때 고유명사를 잘 듣게)."""
        out: list[str] = []
        try:
            for d in (history.items()[-4:] if history.enabled(self.settings) else []):
                for q in ((d.get("title") or ""), (d.get("target") or "")) if isinstance(d, dict) else ():
                    q = " ".join(str(q).split())
                    if 2 <= len(q) <= 20 and "/" not in q and q not in out:
                        out.append(q)
        except Exception:  # noqa: BLE001
            pass
        return out

    def _cloud_switched(self, reason: str) -> None:
        self._notice = {"key": "Deepgram 키가 맞지 않아서 PC 받아쓰기로 들을게요. 설정에서 키를 확인해 주세요.",
                        "credit": "Deepgram 크레딧이 다 돼서 당분간 PC 받아쓰기로 들을게요."}.get(reason)

    def _vocab(self) -> list[str]:
        names = [a.get("name", "") for a in self.settings.get("apps", []) if isinstance(a, dict)]
        try:
            names += app_finder.vocab(60)
        except Exception:  # noqa: BLE001
            pass
        try:
            names += [x.get("phrase", "") for x in learned_store.load() if isinstance(x, dict)]
        except Exception:  # noqa: BLE001
            pass
        return [n for n in dict.fromkeys(names) if n]

    def _corrected(self, text: str) -> tuple[str, Intent]:
        """받아쓴 말을 먼저 바로잡고 명령을 고름 (문맥 보정)."""
        learned = learned_store.load()
        if self.settings.get("voice_learn", True):
            fixed = voice_learn.apply(text)
            if fixed != text:
                log.info("배운 말로 고침: %r -> %r", text, fixed)
                text = fixed
                self.ui.show("thinking", user_text=text)
        if not self.settings.get("stt_correct", True):
            return text, parse(text, learned)
        names = self._vocab()
        fixed = correct.local_fix(text, names)
        if fixed != text:
            log.info("받아쓰기 바로잡음: %r -> %r", text, fixed)
            text = fixed
            self.ui.show("thinking", user_text=text)
        intent = parse(text, learned)
        unsure = intent.kind == "chat" or (intent.kind == "open_app" and not actions.find_app(
            intent.params.get("name", ""), self.settings.get("apps", [])))
        if unsure and self.settings.get("stt_ai_correct", True) and self.brain.available \
                and hasattr(self.brain, "fix_transcript") and correct.near_miss(text, names):
            t0 = time.time()
            fixed = self.brain.fix_transcript(text, names, float(self.settings.get("stt_ai_correct_sec", 2.5)))
            log.info("AI 받아쓰기 교정 %.1f초: %r -> %r", time.time() - t0, text, fixed)
            if fixed != text:
                intent2 = parse(fixed, learned)
                if intent2.kind != "chat" or intent.kind == "chat":
                    text, intent = fixed, intent2
                    self.ui.show("thinking", user_text=text)
        return text, intent

    def _after_reply(self) -> None:
        self._turn_done_at = time.time()
        if self._notice and not self.pending:
            msg, self._notice = self._notice, None
            self._say(msg)
        if self.awake or self.pending:
            self._extend()
            self.ui.show("listening")

    REPEATABLE = {"volume", "yt_key", "yt_speed", "hotkey", "brightness", "window"}

    def _youtube_front(self) -> bool:
        """떠 있는 유튜브 창(앱 먼저)을 맨 앞으로. 없으면 설치된 유튜브 앱을 켬. 둘 다 못 하면 False."""
        import winctl
        w = winctl.youtube_window()
        if w:
            winctl.focus(w)
            self._say("유튜브 앞으로 가져왔어요.")
            return True
        found = actions.find_app("YouTube", []) or actions.find_app("유튜브", [])
        if found and "music" not in str(found[0]).lower() and "뮤직" not in str(found[0]):
            if actions.launch(found[1]) is not False:
                self._say("유튜브 앱 켰어요.")
                return True
        return False

    def _click_text(self, p: dict, text: str) -> None:
        """눈+손: 앞 창에 보이는 버튼·링크 이름을 이 PC 안에서 읽고, 말한 것과 비슷한 걸 누름.
        못 찾으면 화면 조작 AI 로 넘김 (켜져 있을 때만). 보내기·결제·삭제 같은 이름은 먼저 확인."""
        import screen_find
        import screen_control
        import winctl
        name = p.get("name", "")
        if p.get("hands_off"):
            self._say(f"'{name}' 버튼은 돈이나 계정이 걸려 있어서 지훈님이 직접 눌러 주세요.")
            return
        fg = winctl.foreground()
        if fg and winctl.own_focus():
            fg = None
        if not fg:
            self._say("눌러 드릴 창을 못 찾았어요. 그 창을 한 번 앞으로 가져와 주세요.")
            return
        try:
            items = screen_find.items_on_screen(fg.hwnd)
        except Exception:  # noqa: BLE001
            log.exception("화면 글자 읽기 실패")
            items = []
        best = screen_find.button_match(name, items, float(self.settings.get("screen_match_need", 0.72)))
        if not best:
            log.info("화면에서 '%s' 못 찾음 (%d개 봄)", name, len(items))
            if self.settings.get("computer_control", True) and self._screen_routes():
                self._start_agent(f"화면에서 '{name}' 을(를) 찾아 눌러 주세요. 그 밖의 일은 하지 마세요.", text)
            else:
                self._say(f"화면에서 '{name}'{_iga(name)} 안 보여요.")
            return
        label = best.name[:24]
        import pc_commands
        if pc_commands.HANDS_OFF_CLICK.search(best.name):
            self._say(f"'{label}' 버튼은 돈이나 계정이 걸려 있어서 지훈님이 직접 눌러 주세요.")
            return
        if (p.get("risky") or pc_commands.RISKY_CLICK.search(best.name)) and not p.get("confirmed"):
            self.pending = {"type": "click_text", "p": p, "text": text}
            self._say(f"'{label}' 누르면 되돌리기 어려울 수 있어요. 누를까요?")
            return
        if winctl.own_focus():
            winctl.focus(fg)
            time.sleep(0.15)
        screen_control.click(best.x, best.y)
        self._remember("click_text", text, name, "", {})
        self._say(f"'{label}' 눌렀어요.")

    def _youtube_screen_items(self) -> list:
        """떠 있는 유튜브 창 글자 (이 PC 안에서 읽음). 이름 단어장에도 몇 분 넣어 둠 (채널 이름 등)."""
        if not self.settings.get("youtube_screen_first", True):
            return []
        import screen_find
        import winctl
        w = winctl.youtube_window()
        if not w:
            return []
        try:
            items = screen_find.items_on_screen(w.hwnd)
        except Exception:  # noqa: BLE001
            log.exception("화면 글자 읽기 실패")
            return []
        live_vocab.remember_screen([i.name for i in items])
        return items

    def _play_youtube(self, q: str, text: str, named: bool = False) -> None:
        """틀기: 화면에 떠 있는 유튜브 제목을 먼저 보고, 없으면 찾아서 틂.
        말한 이름이 아는 이름과 소리만 비슷하면 그 이름으로 고치고, 애매하면 되물음."""
        hint = actions.spoken_title(text)
        items = self._youtube_screen_items()
        if not named:
            r = self._snap_name(q)
            if r and not r["sure"]:
                self.pending = {"type": "name_confirm", "name": r["name"], "heard": r["heard"], "text": text,
                                "intent": Intent("youtube", {"query": r["text"], "play": True, "_named": True}),
                                "orig": Intent("youtube", {"query": q, "play": True, "_named": True})}
                self._say(f"'{r['name']}' 말씀이세요?")
                return
            if r:
                q = r["text"]
                hint = hint.replace(r["heard"], r["name"]) if hint else hint
                try:
                    heard_log.note_fix(r["heard"], r["name"])
                except Exception:  # noqa: BLE001
                    pass
        if self._play_from_screen(q, hint, text, items=items):
            return
        played = actions.youtube(q, play=True, hints=[hint] if hint and hint != q else None)
        win_track.set_url(getattr(actions, "last_video", "") if played else "")
        self._remember("youtube", text, q, getattr(actions, "last_video", "") if played else "",
                       {"play": bool(played)})
        if played and getattr(actions, "last_open_mode", "") == "app_search":
            self._say(f"보시던 유튜브 창에서 {q} 틀게요.")
            return      # 결과에서 제목을 누른 뒤에 확인함 (_click_search_result)
        self._say(f"{q} 틀어 드릴게요." if played else f"유튜브에서 {q} 찾았어요.")
        if played:
            self._verify_youtube_later(q, actions.last_video)

    def _click_search_result(self, title: str, w) -> None:
        """앱 창(주소창 없음)에서 유튜브 검색칸에 제목을 넣은 뒤, 결과에서 그 제목을 눌러 틂. 못 찾으면 사실대로."""
        heard_at = (getattr(self, "_last_heard", None) or {}).get("at")

        def run() -> None:
            import screen_control
            import screen_find
            best = None
            for _ in range(3):
                time.sleep(1.5)
                if self._stop.is_set():
                    return
                try:
                    items = screen_find.items_on_screen(w.hwnd)
                except Exception:  # noqa: BLE001
                    items = []
                best = screen_find.best_match(title, items, float(self.settings.get("screen_match_need", 0.72)))
                if best:
                    break
            if (getattr(self, "_last_heard", None) or {}).get("at") != heard_at:
                return      # 그사이 다른 말을 했으면 끼어들지 않음
            if not best:
                self._say("같은 유튜브 창에 검색 결과를 띄웠어요. 보고 싶은 영상 제목을 말씀해 주세요.")
                return
            import winctl
            winctl.focus(w)
            time.sleep(0.2)
            screen_control.click(best.x, best.y)
            self._verify_youtube_later(title, getattr(actions, "last_video", ""))

        threading.Thread(target=run, daemon=True, name="yt-click").start()

    def _play_from_screen(self, query: str, hint: str, text: str, items: list | None = None) -> bool:
        """눈: '…틀어줘'면 새로 찾기 전에, 지금 떠 있는 유튜브 창에 비슷한 제목이 있는지 먼저 봄 (이 PC 안에서만).
        있으면 그 창을 앞으로 가져와 그 제목을 누름. 없으면 False (원래대로 찾아서 틂)."""
        if not self.settings.get("youtube_screen_first", True):
            return False
        import screen_find
        import screen_control
        import winctl
        w = winctl.youtube_window()
        if not w:
            return False
        if items is None:
            try:
                items = screen_find.items_on_screen(w.hwnd)
            except Exception:  # noqa: BLE001
                log.exception("화면 글자 읽기 실패")
                return False
        best = None
        for said in [s for s in (hint, query) if s]:
            best = screen_find.best_match(said, items, float(self.settings.get("screen_match_need", 0.72)))
            if best:
                break
        if not best:
            log.info("화면에 비슷한 제목 없음 (%d개 봄): %s", len(items), query)
            return False
        winctl.focus(w)
        time.sleep(0.25)
        screen_control.click(best.x, best.y)
        title = best.name.split(" 조회수")[0][:30]
        self._remember("youtube", text, query, "", {"play": True, "from_screen": True})
        self._say(f"화면에 있던 {title} 틀었어요.")
        self._verify_youtube_later(query, "")
        return True

    # ------------------------------------------------------------ 틀고 나서 확인
    def _verify_youtube_later(self, query: str, url: str, wait: float = 8.0) -> None:
        """틀고 몇 초 뒤 실제로 뜬 창을 봄: 앱 창인지, 말한 영상이 맞는지. 아니면 사실대로 말하고 다음 후보를 물음."""
        heard_at = (getattr(self, "_last_heard", None) or {}).get("at")
        expect_app = bool(actions.prefer_youtube_app and actions.youtube_app_cmd())

        def run() -> None:
            import winctl
            title, w = "", None
            end = time.time() + wait
            while time.time() < end and not self._stop.is_set():
                time.sleep(0.5)
                w = winctl.youtube_window()
                title = actions.youtube_title_of(w.title) if w else ""
                if title:
                    break
            msg, pend = self._youtube_check_msg(query, url, w, title, expect_app)
            if not pend:
                win_track.poll()
                dmsg, dpend = self._youtube_dupe()
                if dpend:
                    msg, pend = (msg + " " + dmsg).strip(), dpend
            # 그사이 다른 말을 했으면 끼어들지 않음 (기록만)
            if msg and (getattr(self, "_last_heard", None) or {}).get("at") == heard_at and not self.pending:
                if pend:
                    self.pending = pend
                    self._extend()   # 호출어 없이 '응'으로 답할 수 있게
                self._say(msg)

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ 하고 나서 화면으로 확인 (눈)
    def _focus_checked(self, w) -> bool:
        """창을 앞으로 가져오고, 정말 앞에 왔는지 보고, 아니면 한 번 더 해 봄."""
        import winctl
        for _ in range(2):
            winctl.focus(w)
            time.sleep(0.25)
            fg = winctl.foreground()
            if fg is None or getattr(fg, "hwnd", None) == w.hwnd:
                return True     # 확인할 수 없으면(시험·다른 OS) 된 것으로 봄
            log.info("창 바꾸기 확인: 앞에 다른 창 (%s), 한 번 더", winctl.describe(fg))
        return False

    def _check_opened(self, name: str, target: str, wait: float = 12.0, poll: float = 0.5) -> str:
        """켠 프로그램 창이 정말 떴는지 봄. 안 떴고 프로그램도 안 돌고 있으면 한 번만 다시 켬.
        돌려주는 값: 'ok' / 'retried_ok' / 'running' (돌고는 있는데 창이 안 보임) / 'failed' / 'skip'."""
        import app_finder
        import winctl
        t = str(target or "")
        if (not self.settings.get("verify_after_open", True) or app_finder.is_game_target(t)
                or t.startswith("curseforge-instance:") or "://" in t):
            return "skip"   # 게임·런처·사이트는 창 이름이 제각각이라 보지 않음
        apps = self.settings.get("apps", [])

        def seen(limit: float) -> bool:
            end = time.time() + limit
            while time.time() < end and not self._stop.is_set():
                if winctl.find(name, apps)[0]:
                    return True
                time.sleep(poll)
            return bool(winctl.find(name, apps)[0])

        if seen(wait):
            log.info("켜고 확인: %s 창 뜸", name)
            return "ok"
        if actions.process_running(t):
            log.info("켜고 확인: %s 창은 안 보이지만 프로그램은 돌고 있음 (트레이 등)", name)
            return "running"
        log.info("켜고 확인: %s 창이 안 떠서 한 번 더 켬", name)
        actions.launch(t)
        if seen(wait):
            return "retried_ok"
        return "failed"

    def _verify_open_later(self, name: str, target: str) -> None:
        if os.environ.get("CLAUDE_VOICE_DRYRUN") == "1":
            return   # 시험 실행에서는 창이 안 뜨니 보지 않음 (_check_opened 는 시험에서 직접 부름)
        heard_at = (getattr(self, "_last_heard", None) or {}).get("at")

        def run() -> None:
            r = self._check_opened(name, target)
            # 그사이 다른 말을 했으면 끼어들지 않음
            if (getattr(self, "_last_heard", None) or {}).get("at") != heard_at or self.pending:
                return
            if r == "retried_ok":
                self._say(f"{name}{_iga(name)} 처음엔 안 떠서 한 번 더 켰더니 떴어요.")
            elif r == "failed":
                self._say(f"{name}{_iga(name)} 두 번 켜 봤는데 창이 안 떠요. 화면을 한번 봐 주세요.")

        threading.Thread(target=run, daemon=True, name="open-check").start()

    def _youtube_check_msg(self, query: str, url: str, w, title: str, expect_app: bool) -> tuple[str, dict | None]:
        """확인 결과로 할 말 (괜찮으면 "")과, 다른 영상 같을 때 걸어 둘 '다음 후보' 대기."""
        import winctl
        if w is None:
            log.info("틀고 확인: 유튜브 창이 안 보임 (%s)", query)
            return "유튜브 창이 아직 안 보여요. 화면을 한번 봐 주세요.", None
        if not title:
            log.info("틀고 확인: 창은 있는데 영상 제목이 안 뜸 (%s)", w.title)
            return "", None
        in_tab = bool(winctl._BROWSER_TAIL.search(w.title))
        if expect_app and in_tab:
            log.info("틀고 확인: 유튜브 앱 대신 브라우저 탭에서 열림 (%s)", w.title)
        score = actions.title_score(query, title)
        log.info("틀고 확인: %r 점수 %.2f 앱=%s", title, score, not in_tab)
        if score >= 0.6:
            return ("앱 대신 크롬 탭에서 열렸어요." if expect_app and in_tab else ""), None
        vid = re.search(r"v=([\w-]{11})", url or "")
        rest = [(v, t) for v, t in getattr(actions, "last_candidates", []) if not vid or v != vid.group(1)]
        if not rest:
            return f"말씀하신 영상이 아닐 수도 있어요. 지금 나오는 건 {title[:30]}이에요.", None
        return (f"지금 나오는 건 {title[:30]}이에요. 말씀하신 게 아니면 다음 후보로 바꿀까요?",
                {"type": "youtube_next", "query": query, "rest": rest[:3]})

    def _ask_server(self, text: str) -> bool:
        """메모·알림을 서버 기억으로 처리하고 PC 목소리로 말함. 서버에 못 붙었으면 False (PC 가 직접)."""
        said = self.link.ask(text)
        if said is None:
            return False
        self._via_server = True     # 서버가 이미 기록함 → 다시 보내지 않음
        try:
            for s in said:
                self._say(s)
        finally:
            self._via_server = False
        return True

    def run_intent(self, intent: Intent, text: str, follow_up: bool) -> None:
        k, p = intent.kind, intent.params
        link = getattr(self, "link", None)
        if link is not None and getattr(self, "_remote", None) is None:
            import server_link
            if k in server_link.SHARED_KINDS and self._ask_server(text):
                return
        if k in self.REPEATABLE or (k == "media" and p.get("cmd") in ("next", "prev")):
            self._last_action = (k, dict(p), text, time.time())
        self._note_target(k, p)
        apps = self.settings.get("apps", [])
        name = self.settings.get("user_name", "")

        if k == "empty":
            return
        if k in OPENING_KINDS:
            win_track.start(f"{k} {p.get('query') or p.get('name') or ''}".strip())
        if k in ("close_app", "window") and (k == "close_app" or p.get("op") == "close") \
                and not p.get("delay") and RECENT_CLOSE.search(normalize(text)):
            self._close_recent(self._close_name(text), text)
            return
        if k == "close_recent":
            self._close_recent(p.get("name") or self._close_name(text), text)
            return
        if k == "wake_only":
            self._say("네, 말씀하세요.")
            return
        if self._low_conf_ask(intent, text):
            return
        if k == "youtube" and not p.get("query") and self._youtube_front():
            return
        if k == "youtube":
            q = p.get("query")
            if q and p.get("ask"):
                self.pending = {"type": "youtube_ask", "query": q}
                self._say(f"유튜브에서 '{q}' 찾아 볼까요?")
                return
            if q and p.get("play"):
                self._play_youtube(q, text, named=bool(p.get("_named")))
            else:
                if q:
                    p = self._snap_or_ask("youtube", p, "query", text)
                    if p is None:
                        return
                    q = p.get("query")
                actions.youtube(q)
                if q:
                    self._remember("youtube", text, q, "", {"play": False})
                self._say(f"유튜브에서 {q} 찾았어요." if q else "유튜브 열었어요.")
        elif k == "search":
            p = self._snap_or_ask("search", p, "query", text)
            if p is None:
                return
            actions.web_search(p["query"], p.get("engine", "google"))
            self._remember("search", text, p["query"], p.get("engine", "google"))
            where = p.get("engine")
            self._say(f"{where}에서 {p['query']} 찾았어요." if where not in (None, "google", "naver")
                      else f"{p['query']} 검색했어요.")
        elif k == "ui":
            a = p["action"]
            if a in ("popup", "notch") and hasattr(self.ui, "set_mode"):
                self.ui.set_mode(a)
                self._say("팝업으로 뺐어요." if a == "popup" else "위에 붙였어요.")
            elif a == "scroll":
                import winctl
                if winctl.own_focus():
                    front = winctl.foreground()
                    if front:
                        winctl.focus(front)
                        time.sleep(0.15)
                actions.press({"down": "pagedown", "up": "pageup", "top": "home", "bottom": "end"}[p["dir"]],
                              p.get("times", 1))
        elif k == "version":
            import updater
            self._say(f"지금 버전은 {updater.current_version()}이에요.")
        elif k == "stt_bench":
            self._start_bench()
        elif k == "update_check":
            import updater
            self._say("새 버전이 있는지 확인해 볼게요.")
            try:
                v = updater.check_and_stage() or updater.ready_version()
            except Exception:  # noqa: BLE001
                log.exception("업데이트 확인 실패")
                v = None
                self._say("업데이트 주소에 연결하지 못했어요. 나중에 다시 해 볼게요.")
                return
            if v and self.request_update_restart:
                self.pending = {"type": "update_apply", "version": v}
                self._say(f"새 버전 {v}을 받아 뒀어요. 지금 적용할까요? 몇 초 꺼졌다 켜져요.")
            elif v:
                self._say(f"새 버전 {v}을 받아 뒀어요. 다음에 켤 때 적용돼요.")
            else:
                self._say("지금이 최신 버전이에요.")
        elif k == "shop":
            where = p.get("engine") or self.settings.get("shop_default", "쿠팡")
            actions.shop(p["query"], where)
            self._remember("shop", text, p["query"], where)
            self._say(f"{where}에서 {p['query']} 찾았어요. 고르셔서 장바구니에 담으시면 돼요.")
        elif k == "mail":
            self._compose_mail(p.get("to"), p.get("topic", ""))
        elif k == "kakao":
            to, topic = p.get("to"), p.get("topic", "")
            if not to:
                self._say("누구한테 보낼지 같이 말씀해 주세요. 예를 들면 '민수한테 카톡으로 늦는다고 보내 줘'.")
            elif not topic:
                self.pending = {"type": "kakao_topic", "to": to}
                self._say(f"{kakao.resolve_room(to, self.settings.get('kakao_names'))} 님께 뭐라고 보낼까요?")
            else:
                self._draft_kakao(to, topic)
        elif k == "open_site":
            actions.open_url(p["url"])
            self._remember("open_site", text, p["name"], p["url"])
            self._say(f"{p['name']} 열었어요.")
        elif k == "open_app":
            found = actions.find_app(p["name"], apps)
            url = None if found else actions.site_url(p["name"])
            if found and "설정" not in str(found[0]) and "settings" not in str(found[1]).lower() and (
                    "claudevoice" in str(found[1]).lower().replace(" ", "")
                    or re.search(r"클로드\s*(음성\s*)?비서", str(found[0]))):
                # 비서 자신을 또 켜지 않음 (설정 창은 따로 '설정 열어 줘')
                self._say("저는 이미 켜져 있어요. 말씀하세요.")
            elif found and not NEW_WINDOW_WORDS.search(normalize(text)) and self._existing_window(p["name"], found):
                # 이미 떠 있으면 새로 또 켜지 않고 그 창을 앞으로 (지훈 2026-12-16: 유튜브 창이 2개씩 뜸)
                w = self._existing_window(p["name"], found)
                if self._focus_checked(w):
                    self._say(f"{p['name']}{_iga(p['name'])} 이미 켜져 있어서 앞으로 가져왔어요.")
                else:
                    self._say(f"{p['name']}{_iga(p['name'])} 이미 켜져 있는데 앞으로 못 가져왔어요. 작업 표시줄에서 한 번 눌러 주세요.")
                self._remember("open_app", text, p["name"], str(found[1]))
            elif found:
                ok = actions.launch(found[1])
                if ok is not False:
                    self._remember("open_app", text, p["name"], str(found[1]))
                self._say(self._launch_said(p["name"], found[1], ok))
                self._quiet_if_game(found[1])
                if ok is not False:
                    self._verify_open_later(p["name"], str(found[1]))
            elif url:
                actions.open_url(url)
                self._remember("open_site", text, p["name"], url)
                self._say(f"{p['name']} 열었어요.")
            elif re.search(r"(노래|음악|영상|동영상|그거|그것|이거|저거|아까|방금|아무거나|뭐|좋은|신나는|조용한|(거|것)$)",
                           p["name"]) or len(p["name"]) > 14:
                # 프로그램 이름이 아니라 '그 노래 틀어줘'처럼 다른 뜻이면 AI 로 할 일을 다시 고름
                if not self._ai_route(text, follow_up, force=True):
                    self._find_and_launch(p["name"], text)
            else:
                self._find_and_launch(p["name"], text)
        elif k == "game_choose":
            games = [a for a in apps if a.get("type") == "game"]
            names = {normalize(g["name"]) for g in games}
            games += [{"name": e.name, "target": e.target} for e in app_finder.games()
                      if normalize(e.name) not in names]
            if len(games) == 1:
                self._launch_app(games[0])
            elif games:
                self.pending = {"type": "game_choose", "games": games}
                shown = ", ".join(g["name"] for g in games[:5])
                more = f" 등 {len(games)}개" if len(games) > 5 else ""
                self._say(f"어떤 게임을 켤까요? {shown}{more} 있어요.")
            else:
                self._say("이 컴퓨터에서 게임을 아직 못 찾았어요. 켤 게임 이름을 말씀해 주세요.")
        elif k == "hotkey":
            import winctl
            if winctl.own_focus():
                front = winctl.foreground()
                if front:
                    winctl.focus(front)
                    time.sleep(0.15)
            actions.hotkey(*p["keys"])
            self._say(p.get("say", "눌렀어요."))
        elif k == "power":
            if p["cmd"] == "cancel":
                actions.power("cancel")
                self._say("컴퓨터 끄기를 취소했어요.")
            elif p.get("confirm"):
                word = {"shutdown": "컴퓨터를 끌까요", "restart": "다시 시작할까요", "sleep": "절전 모드로 할까요"}[p["cmd"]]
                d = int(p.get("delay") or 0)
                self.pending = {"type": "power", "cmd": p["cmd"], "asked": 0, "delay": d}
                self._say(f"{_say_delay(d)} 뒤에 {word}?" if d else f"정말 {word}?")
            else:
                actions.power(p["cmd"])
                self._say("화면을 잠글게요.")
        elif k == "volume":
            actions.volume(p["dir"], p.get("amount", 10))
            back = {"up": "down", "down": "up", "mute": "mute", "mute_on": "mute_off", "mute_off": "mute_on"}.get(p["dir"])
            if back:
                amt = p.get("amount", 10)
                self._set_undo("소리 원래대로", lambda: actions.volume(back, amt))
            self._say({"up": "소리 키웠어요.", "down": "소리 줄였어요.", "mute": "음소거를 바꿨어요.", "mute_on": "음소거했어요.", "mute_off": "소리 다시 켰어요.",
                       "set": f"볼륨 {p.get('amount')}으로 맞췄어요."}[p["dir"]])
        elif k == "media":
            u = getattr(self, "_undo", None)
            if (u and u[2] == "close" and time.time() - u[3] < 120
                    and re.search(r"다시\s*(켜|열어)", text or "")):
                self.run_intent(Intent("undo", {}), text, follow_up)
                return
            actions.media(p["cmd"])
            if p["cmd"] == "play_pause":
                self._set_undo("재생 상태 되돌리기", lambda: actions.media("play_pause"))
            self.ui.show("speaking", reply={"next": "다음 곡", "prev": "이전 곡", "play_pause": "재생/일시정지",
                                            "stop": "정지"}[p["cmd"]])
        elif k == "reminder":
            self._set_reminder(p["due"], p["label"], p["kind"], p.get("repeat", ""))
        elif k == "reminder_ask":
            self.pending = {"type": "reminder_ask", "request": p["request"]}
            from reminders import ask_reply
            self._say(ask_reply(p.get("request", "")))
        elif k == "reminder_list":
            from reminders import list_reply
            self._say(list_reply(self.reminders.upcoming(), left=bool(p.get("left"))))
        elif k == "reminder_extend":
            from reminders import extend_reply
            how, item = self.reminders.extend(p["minutes"])
            self._say(extend_reply(how, item, p["minutes"]))
        elif k == "talk_style":
            import talk_style
            import voices as _v
            _, said = talk_style.apply(p)
            self.speaker.rate = _v.rate_str(_v.parse_rate(talk_style.rate(self.settings.get("tts_rate", "+10%"))))
            self._say(said)
        elif k == "reminder_cancel":
            from reminders import cancel_reply
            n = self.reminders.cancel(p.get("all", False), p.get("at", ""), p.get("label", ""), p.get("span"),
                                      p.get("kind", ""))
            self._say(cancel_reply(n, p))
        elif k == "reminder_move":
            from reminders import move_reply
            self._say(move_reply(self.reminders.move(p, p["due"]), p))
        elif k == "reminder_again":
            from reminders import again_reply
            self._say(again_reply(self.reminders.again()))
        elif k in ("memo_add", "memo_read"):
            from config import data_dir
            f = data_dir() / "memo.txt"
            if k == "memo_add":
                with open(f, "a", encoding="utf-8") as fh:
                    fh.write(f"{datetime.now():%m-%d %H:%M}\t{p['text']}\n")
                self._say(f"기억해 둘게요. {p['text']}." if p.get("fact") else f"메모했어요. {p['text']}.")
            else:
                lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
                items = [ln.split("\t", 1)[-1] for ln in lines if ln.strip()][-3:]
                self._say("메모가 아직 없어요." if not items else "최근 메모예요. " + ", ".join(items) + ".")
        elif k == "help":
            self._say("유튜브 틀고 멈추고 앞뒤로 넘기기, 볼륨과 창 정리, 앱과 사이트 열기, 파일 찾기, 알림과 타이머, "
                      "카톡·메일 써서 보내기, 화면 보고 대답하기, 화면에 보이는 버튼 눌러 주기, 검색과 이미지 찾기, "
                      "오늘 한 일 정리를 할 수 있어요. "
                      "'유튜브 켜고 아이유 노래 틀어줘'처럼 두 가지를 한 번에 말해도 돼요.")
        elif k == "calc":
            self._say(p["say"])
        elif k == "time":
            now = datetime.now()
            self._say(f"지금 {say_time(now, now)}이에요.")
        elif k == "date":
            now = datetime.now()
            self._say(f"오늘은 {now.month}월 {now.day}일 {'월화수목금토일'[now.weekday()]}요일이에요.")
        elif k == "learned":
            cmd = p["command"]
            problems = learned_store.run(cmd, apps, self._say)
            if problems:
                self._say("일부를 못 했어요. " + problems[0])
            elif not any(a.get("type") == "say" for a in cmd.get("actions", [])):
                self._say("했어요.")
        elif k == "learn":
            self._draft_learn(p["request"])
        elif k == "computer":
            r = recipes.match(text)
            if r:
                self._start_recipe(r, text)
            elif not self._launch_instead(text):
                self._start_agent(p.get("goal") or text, text)
        elif k == "booking_toggle":
            self.settings["allow_booking"] = bool(p["on"])
            save_settings(self.settings)
            self._say("예약 허용을 켰어요. 예약 확정 직전에는 꼭 한 번 여쭤볼게요." if p["on"]
                      else "예약 허용을 껐어요. 예약 직전에서 멈출게요.")
        elif k == "recipe_forget":
            self._forget_recipe(p)
        elif k == "web_answer":
            self._web_answer(p["query"], text, follow_up)
        elif k == "image":
            self._image(p["query"], text, follow_up, p.get("ask", False))
        elif k == "image_close":
            showing = getattr(self.ui, "images_showing", None)
            if callable(showing) and not showing() and not re.search(r"사진|이미지|그림|미리보기", text or ""):
                # 띄운 사진이 없는데 '창 닫아' → 앞에 있는 창을 닫는 말 ('닫았어요'라고 거짓말하지 않게)
                return self.run_intent(Intent("window", {"op": "close"}), text, follow_up)
            close = getattr(self.ui, "close_images", None)
            if close:
                close()
            self._say("닫았어요.")
        elif k == "screen_ask":
            self._screen_ask(p.get("mode", "what"), p.get("lang", ""), text)
        elif k == "notify_read":
            self._notify_read(p.get("app", ""))
        elif k == "notify_toggle":
            on = bool(p.get("on"))
            self.settings["notify_enabled"] = on
            save_settings(self.settings)
            self._say("알림을 읽어 드릴게요. 카톡은 읽음 표시가 안 생기게 알림만 읽어요." if on
                      else "이제 알림을 읽어 드리지 않을게요. 필요하면 '방금 뭐 왔어'라고 물어보세요.")
        elif k == "recall":
            self._recall(p, text, follow_up)
        elif k == "history_forget":
            n = history.count()
            if not n:
                self._say("지울 기록이 없어요.")
            else:
                self.pending = {"type": "history_forget"}
                self._say(f"최근 기록 {n}개를 지울까요? 보던 영상, 검색, 연 프로그램, 물어본 것이에요.")
        elif k == "chat":
            r = recipes.match(text) if self.settings.get("computer_control", True) else None
            bare = re.sub(r"[\s.!?]+$", "", text or "").strip()
            if r:
                self._start_recipe(r, text)
            elif (len(bare) <= 12 and len(bare.split()) <= 2 and not re.search(r"(야|니|까|어|지|요|해)$", bare)
                  and (actions.find_app(bare, self.settings.get("apps", [])) or actions.site_url(bare))):
                # '계산기', '디스코드' 처럼 이름만 말하면 켜기
                self.run_intent(Intent("open_app", {"name": bare}), bare + " 켜줘", follow_up)
            elif not self._ai_route(text, follow_up):
                self._chat(text, follow_up)
        elif k in PC_KINDS:
            self._pc_intent(k, p, text, follow_up)
        else:
            self._say("아직 할 줄 모르는 일이에요.")

    # ------------------------------------------------------------ AI 로 할 일 고르기, PC 조작
    def _ai_route(self, text: str, follow_up: bool, force: bool = False) -> bool:
        """규칙이 못 알아들은 명령을 AI 도구 호출로 골라 실행. 실행(또는 되물음)했으면 True."""
        import intent_ai
        if not self.settings.get("intent_ai", True) or not self.brain.available:
            return False
        if not force and not intent_ai.worth_trying(text):
            return False
        try:
            recent = history.items()[-3:] if history.enabled(self.settings) else []
        except Exception:  # noqa: BLE001
            recent = []
        apps = [a.get("name", "") for a in self.settings.get("apps", []) if a.get("name")]
        if getattr(self, "_routing", False):
            return False
        self._routing = True
        try:
            return self._ai_route_now(intent_ai, text, follow_up, recent, apps, force)
        finally:
            self._routing = False

    def _ai_route_now(self, intent_ai, text: str, follow_up: bool, recent: list, apps: list,
                      force: bool = False) -> bool:
        try:
            import winctl
            w = winctl.foreground()
            fg = winctl.describe(w)
        except Exception:  # noqa: BLE001
            fg = ""
        calls = intent_ai.ask(text, self.settings, recent, apps, active=fg or "")
        if not calls:   # 못 골랐으면 부른 쪽이 대화 AI 로 넘김 (예전엔 여기서 "잘 못 알아들었어요")
            return False
        steps = intent_ai.to_intents(calls, text)
        if not steps:
            return False
        self._run_ai_steps(steps, text, follow_up)
        return True

    def _run_ai_steps(self, steps: list, text: str, follow_up: bool) -> None:
        if steps[0][0] == "clarify":
            self.pending = {"type": "clarify", "orig": text, "question": steps[0][1]["question"]}
            self._say(steps[0][1]["question"])
            return
        for i, (kind, params) in enumerate(steps):
            if i:
                time.sleep(1.2 if steps[i - 1][0] in ("open_app", "open_site", "switch_window") else 0.3)
            if kind == "rephrase":
                self.run_intent(parse(params["text"], learned_store.load()), params["text"], follow_up)
            elif kind == "chat":
                self._chat(text, follow_up)
            else:
                self.run_intent(Intent(kind, params), text, follow_up)
            if self.pending:   # 확인을 기다리는 단계가 생기면 거기서 멈춤
                break

    def _find_file(self, p: dict) -> None:
        import winctl
        from datetime import timedelta
        now = datetime.now()
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        since = {"오늘": day0, "어제": day0 - timedelta(days=1), "그저께": day0 - timedelta(days=2),
                 "그제": day0 - timedelta(days=2), "이번주": day0 - timedelta(days=now.weekday()),
                 "지난주": day0 - timedelta(days=now.weekday() + 7), "최근": now - timedelta(days=3),
                 "최근에": now - timedelta(days=3), "방금": now - timedelta(hours=3),
                 "아까": now - timedelta(hours=6)}.get(p.get("when") or "")
        exts = winctl.FILE_KINDS.get(p.get("kind") or "", ())
        words = list(p.get("words") or [])
        label = " ".join(words) or (p.get("kind") or "") or "그"
        self.ui.show("thinking", reply=f"{label} 파일 찾는 중")
        files = winctl.find_files(words, exts, since.timestamp() if since else 0.0)
        if not files:
            self._say(f"바탕화면, 문서, 다운로드에서 {label} 파일을 못 찾았어요.")
            return
        f = files[0]
        more = f" 비슷한 파일이 {len(files) - 1}개 더 있어요." if len(files) > 1 else ""
        if p.get("act") == "open" and f.suffix.lower() not in winctl.RUN_EXTS:
            actions.open_path(str(f))
            self._remember("open_file", f"{label} 파일", f.name, str(f))
            self._say(f"{f.stem} 열었어요.{more}")
        else:
            winctl.reveal(f)
            where = f.parent.name or str(f.parent)
            self._say(f"{where} 폴더에 있는 {f.name}이에요. 탐색기로 보여 드릴게요.{more}")

    def _set_undo(self, label: str, fn, kind: str = "") -> None:
        """방금 한 일을 되돌리는 방법 하나만 기억 ('방금 거 취소')."""
        self._undo = (label, fn, kind, time.time())

    def _reopen_tabs(self, wins: list) -> None:
        import winctl
        if not wins:
            return
        winctl.focus(wins[0])
        time.sleep(0.15)
        for _ in wins:
            actions.hotkey("ctrl", "shift", "t")
            time.sleep(0.1)

    # ------------------------------------------------------------ 창 닫기: 하나만, 애매하면 되물음
    _YT_NAMES = ("유튜브", "유투브", "youtube", "유튜브앱", "youtube앱", "유튜브어플", "영상", "동영상", "유튜브창")

    def _is_yt_name(self, name: str) -> bool:
        return re.sub(r"\(.*?\)|\s", "", name or "").lower() in self._YT_NAMES

    def _yt_windows(self) -> list:
        import winctl
        return [w for w in winctl.windows() if w.exe in winctl.BROWSERS
                and any(v in w.title.lower() for v in winctl.VIDEO_TITLES) and "youtube music" not in w.title.lower()]

    def _find_close_targets(self, name: str) -> list:
        import winctl
        if self._is_yt_name(name):
            return self._yt_windows()
        return winctl.find(name, self.settings.get("apps", []))[0]

    def _close_name(self, text: str) -> str:
        """'잘못 틀어진 유튜브만 닫아줘' -> '유튜브' (닫을 대상 이름, 없으면 "")."""
        drop = {"잘못", "방금", "아까", "새로", "나중에", "마지막", "마지막에", "마지막으로", "두", "번째", "두번째", "늦게", "막",
                "실수로", "엉뚱하게", "엉뚱한", "틀어진", "틀어", "진", "튼", "틀은", "틀었던", "열린", "연", "열었던", "켜진", "켠",
                "켰던", "뜬", "생긴", "나온", "띄운", "들어온", "거", "것", "거만", "것만", "창", "탭", "애", "놈", "화면", "만",
                "하나만", "하나", "좀", "클로드", "그", "저", "이", "닫아", "닫아줘", "꺼", "꺼줘", "없애", "없애줘", "종료", "종료해",
                "치워", "치워줘", "줘", "줄래", "주세요", "버려", "창만", "탭만", "애만", "그거", "저거", "이거", "아니",
                "다", "전부", "모두", "싹", "몽땅", "둘", "셋", "개", "두개", "세개"}
        out = []
        for w in normalize(text).split():
            if w in drop:
                continue
            w2 = re.sub(r"(만|은|는|을|를)$", "", w) if len(w) > 2 else w
            if w2 and w2 not in drop:
                out.append(w2)
        name = " ".join(out).strip()
        return "유튜브" if name in ("영상", "동영상", "유튜브영상") else name

    def _win_label(self, w) -> str:
        import winctl
        if w.exe in winctl.BROWSERS and any(v in w.title.lower() for v in winctl.VIDEO_TITLES):
            t = actions.youtube_title_of(w.title)
            return f"'{t[:24]}' 유튜브" if t else "유튜브"
        return winctl.describe(w) or w.exe.removesuffix(".exe")

    def _close_one(self, w, name: str = "", mine=None) -> bool:
        """창 하나만 닫음 (브라우저면 그 탭만). 되돌리기도 걸어 둠. 닫혔으면 True."""
        import winctl
        mine = mine or win_track.is_ours(w.hwnd)
        label = self._win_label(w)
        if w.exe in winctl.BROWSERS:
            winctl.close_tab(w)
            url = getattr(mine, "url", "") if mine else ""
            if url:
                def reopen(u=url):
                    old = actions.reuse_youtube_window
                    actions.reuse_youtube_window = False
                    try:
                        actions.open_youtube(u) if "youtube.com/" in u else actions.open_url(u)
                    finally:
                        actions.reuse_youtube_window = old
                self._set_undo("닫은 창 다시 열기", reopen, "close")
            else:
                self._set_undo("닫은 탭 다시 열기", lambda: self._reopen_tabs([w]), "close")
        else:
            winctl.close(w)
            if winctl.still_open([w]):
                # 저장할지 묻는 창 같은 게 떠서 안 닫혔으면 사실대로 말함
                self._say(f"{label}{_iga(label)} 저장할지 묻고 있어서 아직 안 닫혔어요. 화면에서 골라 주세요.")
                return False
            name_ = name or label
            self._set_undo(f"{name_} 다시 켜기", lambda: self.run_intent(Intent("open_app", {"name": name_}),
                                                                     name_ + " 켜줘", False), "close")
        win_track.forget(w.hwnd)
        self._say(f"방금 연 {label} 하나만 닫았어요." if mine else f"{label} 닫았어요.")
        return True

    def _close_candidates(self) -> list:
        import winctl
        out = []
        for w in winctl.windows():
            if w.exe in ("python.exe", "pythonw.exe") or not w.title.strip():
                continue
            out.append(w)
        return out[:4]

    def _ask_close_pick(self, wins: list, name: str = "") -> None:
        wins = list(wins)[:4]
        labels = [self._win_label(w) for w in wins]
        mine = next((w for w in wins if win_track.is_ours(w.hwnd)), None)
        listing = ", ".join(f"{i + 1}번 {lb}" for i, lb in enumerate(labels))
        self.pending = {"type": "close_pick", "wins": wins, "labels": labels, "mine": mine.hwnd if mine else None}
        self._extend()
        what = f"{name} 창이" if name else "창이"
        if mine:
            self._say(f"{what} {len(wins)}개예요. 방금 제가 연 {self._win_label(mine)} 하나만 닫을까요? "
                      f"다른 걸 닫으려면 번호로 말씀해 주세요. {listing}.")
        else:
            self._say(f"{what} {len(wins)}개예요. {listing}. 몇 번을 닫을까요?")

    def _close_recent(self, name: str, text: str) -> None:
        """'잘못 틀어진 것만 닫아줘': 비서가 가장 최근에 연 창 하나만. 모르면 되물음 (짐작해서 닫지 않음)."""
        import winctl
        mine = win_track.opened()
        if name:
            hit = {w.hwnd for w in self._find_close_targets(name)}
            mine = [it for it in mine if it.hwnd in hit]
        if mine:
            it = mine[0]
            live = {w.hwnd: w for w in winctl.windows()}
            w = live.get(it.hwnd) or winctl.Win(it.hwnd, it.title, it.exe)
            if self._close_one(w, name, mine=it):
                self._remember("close_app", text, name or self._win_label(w))
            return
        cands = self._find_close_targets(name) if name else self._close_candidates()
        if not cands:
            self._say("방금 제가 연 창을 못 찾았어요. 닫을 창 이름을 말씀해 주세요.")
            return
        if len(cands) == 1:
            self.pending = {"type": "close_pick", "wins": cands, "labels": [self._win_label(cands[0])], "mine": None}
            self._extend()
            self._say(f"방금 제가 연 창은 못 찾았어요. {self._win_label(cands[0])} 창을 닫을까요?")
            return
        self._ask_close_pick(cands, name)

    _ORD = {"첫": 0, "처음": 0, "하나": 0, "1": 0, "두": 1, "둘": 1, "2": 1, "세": 2, "셋": 2, "3": 2,
            "삼": 2, "네": 3, "넷": 3, "4": 3, "사": 3}

    def _answer_close(self, pd: dict, text: str) -> bool:
        import winctl
        t = normalize(text)
        wins = pd["wins"]
        if pd["type"] == "close_many":
            if is_yes(t) or re.search(r"(다\s*닫아|전부|모두|싹)", t):
                for w in wins:
                    winctl.close_tab(w) if w.exe in winctl.BROWSERS else winctl.close(w)
                    win_track.forget(w.hwnd)
                    time.sleep(0.1)
                self._say(f"{len(wins)}개 다 닫았어요.")
            else:
                self._say("안 닫았어요.")
            return True
        if re.search(r"(취소|됐어|그만|닫지\s*마|놔둬|놔\s*둬|그냥\s*둬|그대로)", t):
            self._say("안 닫았어요.")
            return True
        pick = None
        m = re.search(r"(\d|첫|두|세|네|하나|둘|셋|넷|삼|사)\s*(?:번째|번|째)", t)
        if m:
            pick = self._ORD.get(m.group(1))
        elif re.search(r"(맨\s*위|위에|처음|먼저)", t):
            pick = 0
        elif re.search(r"(방금|새로|나중|마지막|아래)", t):
            mine = pd.get("mine")
            pick = next((i for i, w in enumerate(wins) if w.hwnd == mine), len(wins) - 1)
        elif ALL_WORDS.search(t):
            self.pending = {"type": "close_many", "wins": wins}
            self._say(f"{len(wins)}개를 다 닫을까요?")
            return True
        elif is_yes(t):
            mine = pd.get("mine")
            if mine:
                pick = next((i for i, w in enumerate(wins) if w.hwnd == mine), None)
            elif len(wins) == 1:
                pick = 0
        elif is_no(t):
            self._say("안 닫았어요.")
            return True
        if pick is None:
            best, sc = None, 0.0
            for i, lb in enumerate(pd.get("labels") or []):
                v = actions.title_score(text, lb)
                if v > sc:
                    best, sc = i, v
            if best is not None and sc >= 0.6:
                pick = best
        if pick is None or not 0 <= pick < len(wins):
            if is_yes(t):
                self.pending = pd
                self._say("몇 번을 닫을까요?")
                return True
            return False
        self._close_one(wins[pick])
        return True

    def _existing_window(self, name: str, found) -> object | None:
        """켜 달라는 앱이 이미 떠 있으면 그 창 (새로 또 켜지 않으려고)."""
        import winctl
        if self._is_yt_name(name) or re.sub(r"\s", "", str(found[0])).lower() in ("youtube", "유튜브"):
            return winctl.youtube_window()
        wins, in_browser = winctl.find(name, self.settings.get("apps", []))
        if wins and not in_browser:
            return wins[0]
        t = os.path.basename(str(found[1]).strip('"')).lower()
        if t.endswith(".exe"):
            for w in winctl.windows():
                if w.exe == t:
                    return w
        return None

    def _youtube_dupe(self) -> tuple[str, dict | None]:
        """틀고 나서 유튜브 창이 2개가 됐으면 (영상 두 개가 같이 나옴) 먼저 있던 창을 닫을지 물음."""
        wins = self._yt_windows()
        if len(wins) < 2:
            return "", None
        ours = [w for w in wins if win_track.is_ours(w.hwnd)]
        old = [w for w in wins if not win_track.is_ours(w.hwnd)]
        if not ours or not old:
            return "", None
        lb = self._win_label(old[0])
        log.info("틀고 확인: 유튜브 창이 %d개 (새로 연 창 + 보던 창)", len(wins))
        return (f"유튜브 창이 {len(wins)}개가 됐어요. 전에 보시던 {lb} 창을 닫을까요?",
                {"type": "close_pick", "wins": [old[0]], "labels": [lb], "mine": None})

    def _pc_intent(self, k: str, p: dict, text: str, follow_up: bool) -> None:
        import winctl
        apps = self.settings.get("apps", [])
        if k == "close_app" and p.get("delay"):
            import threading
            name = p["name"]
            t = threading.Timer(p["delay"], lambda: self.run_intent(Intent("close_app", {"name": name}), text, False))
            t.daemon = True
            t.start()
            self._close_timer = t
            self._say(f"{_say_delay(p['delay'])} 뒤에 {name} 닫을게요.")
            return
        if k == "close_app":
            p = dict(p)
            p["name"] = re.sub(r"\s*(?:싹\s*)?(?:다|전부|모두|몽땅|둘\s*다|셋\s*다|[두세]\s*개\s*다)$", "", p["name"]).strip() or p["name"]
            wins = self._find_close_targets(p["name"])
            if not wins:
                self._say(f"켜져 있는 {p['name']} 창을 못 찾았어요.")
                return
            if len(wins) > 1:
                # 여러 개를 한꺼번에 닫지 않음 (지훈 2026-12-16: 보던 것까지 다 꺼짐) — 다 닫으라고 해도 한 번 확인
                if ALL_WORDS.search(normalize(text)):
                    self.pending = {"type": "close_many", "wins": wins[:6], "name": p["name"]}
                    self._say(f"{p['name']} 창 {len(wins[:6])}개를 다 닫을까요?")
                else:
                    self._ask_close_pick(wins, p["name"])
                return
            if self._close_one(wins[0], p["name"]):
                self._remember("close_app", text, p["name"])
        elif k == "switch_window" and re.sub(r"\(.*?\)|\s", "", p["name"]).lower() in ("유튜브", "유투브", "youtube",
                                                                                         "유튜브앱", "youtube앱"):
            if not self._youtube_front():
                actions.youtube(None)
                self._say("유튜브 열었어요.")
        elif k == "switch_window":
            wins, _ = winctl.find(p["name"], apps)
            if wins:
                if self._focus_checked(wins[0]):
                    self._say(f"{p['name']}{_euro(p['name'])} 바꿨어요.")
                else:
                    self._say(f"{p['name']} 창을 앞으로 못 가져왔어요. 작업 표시줄에서 한 번 눌러 주세요.")
            elif actions.find_app(p["name"], apps):
                self.run_intent(Intent("open_app", {"name": p["name"]}), text, follow_up)
            elif getattr(self, "_routing", False) or not self._ai_route(text, follow_up, force=True):
                self._say(f"켜져 있는 {p['name']} 창을 못 찾았어요.")
        elif k == "window":
            op = p["op"]
            if op == "desktop":
                winctl.show_desktop()
                self._set_undo("창 다시 띄우기", winctl.show_desktop)
                self._say("바탕화면이에요.")
                return
            fg = winctl.foreground()
            if p.get("name") and op in ("min", "max", "restore"):
                # '크롬 창 내려', '유튜브 최소화' — 앞에 있는 창이 아니라 이름 붙은 창
                wins, _ = winctl.find(p["name"], apps)
                if not wins:
                    self._say(f"켜져 있는 {p['name']} 창을 못 찾았어요.")
                    return
                fg = wins[0]
            if op in ("snap_left", "snap_right"):
                if not fg:
                    self._say("앞에 있는 창을 못 찾았어요.")
                    return
                if winctl.own_focus():
                    winctl.focus(fg)
                    time.sleep(0.15)
                actions.hotkey("win", "left" if op == "snap_left" else "right")
                self._say("왼쪽 반으로 붙였어요." if op == "snap_left" else "오른쪽 반으로 붙였어요.")
                return
            if op == "fullscreen" or op == "fullscreen_off":
                if fg and "youtube" in fg.title.lower():
                    actions.press("f")
                else:
                    actions.press("f11")
                self._say("전체 화면으로 바꿨어요." if op == "fullscreen" else "전체 화면을 풀었어요.")
                return
            if not fg:
                self._say("앞에 있는 창을 못 찾았어요.")
                return
            if op == "close":
                if fg.exe in winctl.BROWSERS:
                    winctl.close_tab(fg)
                    self._set_undo("닫은 탭 다시 열기", lambda: self._reopen_tabs([fg]), "close")
                    self._say("탭을 닫았어요.")
                else:
                    winctl.close(fg)
                    self._undo = None
                    if winctl.still_open([fg]):
                        self._say("저장할지 묻는 창이 떠서 아직 안 닫혔어요.")
                    else:
                        self._say("창을 닫았어요.")
            else:
                winctl.show(fg, op)
                self._set_undo("창 크기 되돌리기", lambda: winctl.show(fg, "restore"))
                self._say("창을 내렸어요." if op == "min" else "창을 크게 했어요.")
        elif k == "open_settings":
            winctl.open_settings(p.get("uri") or "ms-settings:")
            if p.get("toggle"):
                self._say(f"{p.get('name')} 켜고 끄기는 윈도우가 막아 둬서 설정 화면을 열었어요. 거기서 눌러 주세요.")
            else:
                self._say(f"{p.get('name') or ''} 설정을 열었어요.".strip())
        elif k == "monitor_off":
            self._say("화면을 끌게요. 마우스를 움직이면 다시 켜져요.")
            threading.Thread(target=actions.monitor_off, daemon=True).start()
        elif k == "dark_mode":
            try:
                was = actions.dark_mode(p["on"])
            except Exception:  # noqa: BLE001
                log.exception("어두운 모드 바꾸기 실패")
                winctl.open_settings("ms-settings:colors")
                self._say("바로 바꾸지 못해서 색 설정을 열었어요.")
                return
            self._set_undo("화면 모드 원래대로", lambda: actions.dark_mode(was))
            self._say("어두운 모드로 바꿨어요." if p["on"] else "밝은 모드로 바꿨어요.")
        elif k == "brightness":
            self.ui.show("thinking", reply="밝기 바꾸는 중")
            v = actions.brightness(p.get("dir", ""), p.get("value"))
            if v is None:
                winctl.open_settings("ms-settings:display")
                self._say("이 모니터는 밝기를 말로 못 바꿔요. 디스플레이 설정을 열었어요. 모니터 버튼으로도 바꿀 수 있어요.")
            else:
                self._say(f"밝기를 {v}%로 했어요.")
        elif k == "open_folder":
            path = winctl.folder_path(p["name"])
            if path and path.exists():
                actions.open_path(str(path))
                self._say(f"{p['name']} 폴더를 열었어요.")
            else:
                self._say(f"{p['name']} 폴더를 못 찾았어요.")
        elif k == "open_recent_download":
            f = winctl.newest_download()
            if not f:
                self._say("다운로드 폴더에 파일이 없어요.")
            elif f.suffix.lower() in (".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".scr", ".com", ".lnk"):
                actions.open_path(str(f.parent))
                self._say(f"제일 최근 파일은 {f.name}이에요. 실행 파일이라 바로 열지 않고 폴더를 열었어요.")
            else:
                actions.open_path(str(f))
                self._say(f"{f.name} 열었어요.")
        elif k == "clipboard_read":
            clip = winctl.clipboard_text()
            if not clip:
                self._say("복사해 둔 글이 없어요.")
            elif len(clip) > 400:
                self._say(clip[:400] + " ... 길어서 여기까지 읽었어요.")
            else:
                self._say(clip)
        elif k == "clipboard_ask":
            clip = winctl.clipboard_text()
            if not clip:
                self._say("복사해 둔 글이 없어요.")
            else:
                self._chat(text, follow_up, context="복사해 둔 글:\n" + clip[:4000], record=False)
        elif k == "type_text":
            actions.type_text(p["text"])
            self._set_undo("입력한 글 지우기", lambda: actions.hotkey("ctrl", "z"))
            self._say("입력했어요.")
        elif k == "hush":
            self.ui.show("listening")
        elif k == "repeat":
            last = getattr(self, "_last_reply", "")
            self._say(last or "아직 드린 말씀이 없어요.")
        elif k == "thanks":
            import random
            self._say(random.choice(["천만에요.", "별말씀을요.", "언제든지요.", "도움이 됐다니 다행이에요."]))
        elif k == "now_playing":
            t_ = winctl.now_playing()
            self._say(f"지금 {t_} 나오고 있어요." if t_ else "지금 재생 중인 노래 창을 못 찾았어요.")
        elif k == "find_file":
            self._find_file(p)
        elif k in ("yt_key", "yt_speed"):
            self._video_keys(k, p)
        elif k == "again":
            last = getattr(self, "_last_action", None)
            if not last or time.time() - last[3] > 180:
                self._say("다시 할 게 없어요. 무엇을 할까요?")
                return
            self.run_intent(Intent(last[0], dict(last[1])), last[2], follow_up)
        elif k == "more":
            self._more(p, text, follow_up)
        elif k == "multi":
            self._run_steps(p["steps"], text, follow_up)
        elif k == "undo":
            u = getattr(self, "_undo", None)
            if (not u or time.time() - u[3] > 600) and p.get("ctrlz"):
                actions.hotkey("ctrl", "z")
                self._say("실행 취소했어요.")
                return
            if not u or time.time() - u[3] > 600:
                self._say("되돌릴 수 있는 게 없어요.")
                return
            self._undo = None
            try:
                u[1]()
                self._say(f"{u[0]} 했어요.")
            except Exception:  # noqa: BLE001
                log.exception("되돌리기 실패")
                self._say("되돌리지 못했어요.")
        elif k == "recycle_empty":
            self.pending = {"type": "recycle_empty"}
            self._say("휴지통을 비우면 되돌릴 수 없어요. 비울까요?")
        elif k == "click_text":
            self._click_text(p, text)

    def _run_steps(self, steps: list, text: str, follow_up: bool) -> None:
        """여러 단계를 차례로. 중간 대답은 모아서 마지막에 한 번에 말함."""
        said: list[str] = []
        self._collect = said
        try:
            for i, (kind, params, part) in enumerate(steps):
                if i:
                    time.sleep(1.2 if steps[i - 1][0] in ("open_app", "open_site", "switch_window") else 0.3)
                self.run_intent(Intent(kind, params), part, follow_up)
                if self.pending:
                    break
        finally:
            self._collect = None
        if said:
            self._say(" ".join(dict.fromkeys(said)))

    def _more(self, p: dict, text: str, follow_up) -> None:
        """'조금만 더 크게' 를 방금 다룬 것에 맞춰 처리합니다. 3분 넘었거나 처음이면 밝기·속도 말이 아닌 한 볼륨."""
        up = p.get("dir") == "up"
        word = p.get("word", "")
        last = getattr(self, "_last_action", None)
        kind = last[0] if last and time.time() - last[3] <= 180 else ""
        lp = last[1] if kind else {}
        if word in ("밝게", "어둡게") or kind == "brightness":
            intent = Intent("brightness", {"dir": "up" if up else "down"})
        elif word in ("빠르게", "느리게", "빨리") or kind in ("yt_speed",) or (kind == "yt_key" and "shift" in lp.get("keys", [])):
            intent = Intent("yt_key", {"keys": ["shift", "." if up else ","], "times": 1,
                                       "say": "조금 빠르게 했어요." if up else "조금 느리게 했어요."})
        elif kind == "hotkey" and lp.get("keys") in (["ctrl", "="], ["ctrl", "-"]):
            intent = Intent("hotkey", {"keys": ["ctrl", "=" if up else "-"], "say": "크게 했어요." if up else "작게 했어요."})
        else:
            intent = Intent("volume", {"dir": "up" if up else "down", "amount": 10})
        self.run_intent(intent, text, follow_up)

    def _video_keys(self, k: str, p: dict) -> None:
        """유튜브 영상 조작: 유튜브 창을 앞으로 가져와 단축키를 누름."""
        import winctl
        w = winctl.video_window()
        if not w:
            self._say("유튜브 영상 창을 못 찾았어요. 먼저 영상을 틀어 주세요.")
            return
        front = winctl.foreground()
        if winctl.own_focus() or not front or front.hwnd != w.hwnd:
            winctl.focus(w)
            time.sleep(0.2)
        if k == "yt_speed":
            for _ in range(7):
                actions.hotkey("shift", ",")
                time.sleep(0.04)
            for _ in range(max(0, p["steps"] - 1)):
                actions.hotkey("shift", ".")
                time.sleep(0.04)
        else:
            keys = p["keys"]
            for _ in range(max(1, int(p.get("times", 1)))):
                actions.hotkey(*keys)
                time.sleep(0.05)
            back = {"j": "l", "l": "j"}.get(keys[0]) if len(keys) == 1 else None
            if back:
                n = max(1, int(p.get("times", 1)))
                self._set_undo("원래 자리로 되돌려", lambda: [actions.hotkey(back) for _ in range(n)])
        self._say(p.get("say", "했어요."))

    def _launch_app(self, app: dict) -> None:
        if app.get("target"):
            ok = actions.launch(app["target"])
            self._say(self._launch_said(app["name"], app["target"], ok))
            self._quiet_if_game(app["target"])
            return
        found = actions.find_app(app["name"], self.settings.get("apps", []))
        if found:
            ok = actions.launch(found[1])
            self._say(self._launch_said(app["name"], found[1], ok))
            self._quiet_if_game(found[1])
        else:
            self._find_and_launch(app["name"])

    def _press_curseforge_play(self, name: str) -> None:
        res = actions.curseforge_play(name, float(self.settings.get("curseforge_wait_sec", 45)))
        if res.get("ok"):
            return
        step = res.get("step", "")
        if step == "no_window":
            self._say("커스포지 창이 안 떠서 실행하지 못했어요.")
        else:
            self._say(f"커스포지에서 {name}의 플레이 버튼을 못 찾았어요. 플레이만 눌러 주세요.")
        self._hide()

    @staticmethod
    def _launch_said(name: str, target, ok) -> str:
        src = "curseforge" if str(target or "").startswith("curseforge-instance:") else "start"
        return app_finder.launch_line(app_finder.Entry(name, str(target or ""), src), ok is not False)

    def _quiet_if_game(self, target) -> None:
        """게임을 켰으면 이어듣기를 바로 닫음. 게임 소리·혼잣말을 AI 에 보내지 않아서
        쓸데없는 AI 호출과 지연이 없고, 다음 명령은 다시 '클로드'로 부르면 됩니다.
        CurseForge 인스턴스면 CurseForge 창의 Play 버튼까지 대신 누름."""
        t = str(target or "")
        if t.startswith("curseforge-instance:") and app_finder.curseforge_app():
            name = app_finder.instance_name(app_finder.Entry("", t, "curseforge"))
            threading.Thread(target=self._press_curseforge_play, args=(name,), daemon=True,
                             name="cf-play").start()
        if app_finder.is_game_target(t):
            self.game.launched_game(t)
            self.pending = None
            self.awake_until = 0
            self._hide()

    def _find_and_launch(self, spoken: str, text: str = "") -> None:
        """설정에 없는 프로그램: 이 PC 에서 스스로 찾고, 애매하면 물어보고, 맞추면 기억함.
        '○○ 틀어줘'인데 이 PC 에 그런 프로그램이 확실히 없으면 영상 제목으로 보고 틂 (화면에 있는 것부터)."""
        self.ui.show("thinking", user_text=spoken)
        found = app_finder.resolve(spoken, self.settings)
        e = found.entry
        if not (e and found.sure) and text and play_ask(text):
            log.info("'틀어줘'인데 프로그램이 아님 -> 영상으로: %s", spoken)
            self._play_youtube(spoken, text)
            return
        if e and found.sure:
            ok = actions.launch(e.target)
            if found.how != "remembered" and ok is not False:
                app_finder.remember(spoken, e)
            if ok is not False:
                self._remember("open_app", spoken, app_finder.say_name(e), str(e.target))
            self._say(app_finder.launch_line(e, ok is not False))
            self._quiet_if_game(e.target)
        elif e:
            self.pending = {"type": "app_confirm", "spoken": spoken, "entry": e.to_dict(), "asked": 0}
            self._say(f"{app_finder.say_name(e)} 말씀이세요?")
        else:
            self.pending = {"type": "steam_store", "query": spoken}
            self._say(f"이 컴퓨터에서 {spoken}은 못 찾았어요. 스팀 상점에서 찾아볼까요?")

    def _set_reminder(self, due, label, kind, repeat: str = "") -> None:
        if repeat:
            self.reminders.add(due, label, kind, repeat)
        else:
            self.reminders.add(due, label, kind)
        now = datetime.now()
        if repeat:
            self._say(f"{say_repeat(due, repeat)}에 알려 드릴게요. 처음은 {say_time(due, now)}이에요.")
        elif kind == "timer":
            self._say(f"{say_duration(due - now)} 타이머 맞췄어요.")
        elif (due - now).total_seconds() < 3 * 3600 and due.date() == now.date():
            self._say(f"{say_duration(due - now)} 뒤, {say_time(due, now)}에 알려 드릴게요.")
        else:
            self._say(f"{say_time(due, now)}에 알려 드릴게요.")

    # ------------------------------------------------------------ 되묻기 처리
    def _handle_pending(self, text: str) -> bool:
        """처리했으면 True. 상관없는 말이면 대기를 풀고 False."""
        pd = self.pending
        self.pending = None
        typ = pd["type"]
        # '아니, 크롬은 닫고 유튜브 앱에서 틀어달라고' — 거절이 아니라 고쳐 말한 새 명령: 앞 대화를 보고 다시 판단
        if typ in ("rule_confirm", "clarify") and correction_rest(text):
            log.info("되물음에 고쳐 말함 -> 새 명령으로 다시 판단")
            return False
        if typ == "misheard":
            t = (text or "").strip()
            if not t or is_no(t) or re.fullmatch(r"(됐어|괜찮아|취소|그만|아니야\s*됐어)", normalize(t)):
                self._say("알겠어요.")
                return True
            orig = pd.get("orig") or ""
            try:
                heard_log.set_meant(t)
            except Exception:  # noqa: BLE001
                pass
            if orig and self.settings.get("voice_learn", True):
                pair = voice_learn.learn(orig, t)
                if pair:
                    log.info("잘못 들었다고 하신 뒤 다시 말한 것에서 배움: %r -> %r", *pair)
                    self._teach_if_name(pair[1])
            self._last_heard = None
            self.handle_text(t, True)
            return True
        if typ == "name_confirm":
            orig = pd["orig"]
            okey = "query" if "query" in orig.params else "name"
            kind, rest = self._confirm_kind(text, orig, okey)
            if kind == "fix" and normalize(rest).replace(" ", "") == normalize(pd["name"]).replace(" ", ""):
                kind = "yes"
            if kind == "yes":
                live_vocab.teach(pd["name"])
                voice_learn.remember_pair((pd["heard"], pd["name"]))
                self._terms = (0.0, [])
                self.run_intent(pd["intent"], pd["text"], True)
                return True
            if kind == "no":
                live_vocab.reject(pd["heard"], pd["name"])    # 다음엔 이 맞춤을 묻지 않음
                self.run_intent(pd["orig"], pd["text"], True)
                return True
            if kind == "hold":
                self.pending = pd
                self._say("네, 기다릴게요.")
                return True
            if kind == "unsure" and not pd.get("reasked"):
                pd["reasked"] = True
                self.pending = pd
                self._say("맞아요, 아니에요? 한 번만 더 말씀해 주세요.")
                return True
            if kind == "unsure":
                self._say("알겠어요. 다시 말씀해 주세요.")
                return True
            if kind == "cancel":
                self._say("알겠어요.")
                return True
            if kind == "new":
                return self._confirm_moved_on(rest)
            if kind == "fix":
                # '아니 윤가놈' — 그 이름으로 배우고 바로 그걸로 함
                live_vocab.reject(pd["heard"], pd["name"])
                live_vocab.teach(rest)
                voice_learn.remember_pair((pd["heard"], rest))
                self._terms = (0.0, [])
                params = dict(orig.params)
                if params.get(okey):
                    params[okey] = params[okey].replace(pd["heard"], rest) if pd["heard"] in params[okey] else rest
                else:
                    params[okey] = rest
                self.run_intent(Intent(orig.kind, params), pd["text"], True)
                return True
            return False
        if typ == "low_conf":
            return self._answer_low_conf(pd, text)
        if typ in ("close_pick", "close_many"):
            return self._answer_close(pd, text)
        if typ == "voice_samples_ok":
            held, self._held_sample = self._held_sample, None
            if is_yes(text) or is_no(text):
                self.settings["voice_samples"] = bool(is_yes(text))
                try:
                    save_settings(self.settings)
                except Exception:  # noqa: BLE001
                    log.exception("설정 저장 실패")
                if is_yes(text):
                    if held:
                        voice_learn.save_sample(*held)
                    self._say("네, 이 PC 안에만 모아 둘게요. 설정에서 언제든 끄고 지울 수 있어요.")
                else:
                    self._say("알겠어요. 녹음은 모으지 않고, 고친 말만 기억할게요.")
                return True
            return False
        if typ == "click_text":
            if is_yes(text):
                self._click_text(dict(pd["p"], risky=False, confirmed=True), pd["text"])
            else:
                self._say("안 눌렀어요.")
            return True
        if typ == "recycle_empty":
            if is_yes(text):
                import winctl
                ok = winctl.empty_recycle_bin()
                self._say("휴지통을 비웠어요." if ok else "휴지통을 비우지 못했어요.")
            else:
                self._say("그대로 둘게요.")
            return True
        if typ == "rule_confirm":
            if is_yes(text):
                self.run_intent(Intent(pd["kind"], pd["params"]), pd["text"], True)
                return True
            if is_no(text):
                self._say("알겠어요. 다시 말씀해 주세요.")
                return True
            return False
        if typ == "clarify":
            ans = text.strip()
            if is_no(ans) or _has_word(normalize(ans), "됐어", "취소", "그만"):
                self._say("알겠어요.")
                return True
            text2, intent = self._corrected(ans)
            if intent.kind != "chat":
                self.run_intent(intent, text2, True)
                return True
            merged = f"{pd['orig']} (내가 '{pd['question']}' 하고 물었고 대답은 '{ans}')"
            if not self._ai_route(merged, True, force=True):
                self._chat(f"{pd['orig']} {ans}", True)
            return True
        if typ == "power":
            if is_yes(text):
                d = int(pd.get("delay") or 0)
                actions.power(pd["cmd"], d)
                if d:
                    msg = (f"{_say_delay(d)} 뒤에 " + {"shutdown": "컴퓨터를 끌게요", "restart": "다시 시작할게요",
                                                      "sleep": "절전 모드로 들어갈게요"}[pd["cmd"]]
                           + ". 취소하려면 '종료 취소'라고 해 주세요.")
                else:
                    msg = {"shutdown": "10초 뒤에 컴퓨터를 끌게요. 취소하려면 '종료 취소'라고 해 주세요.",
                           "restart": "10초 뒤에 다시 시작할게요.", "sleep": "절전 모드로 들어갈게요."}[pd["cmd"]]
                self._say(msg)
                self._end_conversation(silent=True, keep_ui=True)
                return True
            if is_no(text) or pd["asked"] >= 1:
                self._say("취소했어요.")
                return True
            pd["asked"] += 1
            self.pending = pd
            self._say("'응' 또는 '아니'로 말씀해 주세요.")
            return True
        if typ == "app_confirm":
            e = app_finder.Entry(**pd["entry"])
            if is_yes(text):
                ok = actions.launch(e.target)
                app_finder.remember(pd["spoken"], e)
                self._say(app_finder.launch_line(e, ok is not False, "다음부터는 바로 켤게요."))
                self._quiet_if_game(e.target)
                return True
            if is_no(text) or pd["asked"] >= 1:
                self._say("알겠어요. 프로그램 이름을 조금 다르게 다시 말씀해 주세요.")
                return True
            pd["asked"] += 1
            self.pending = pd
            self._say(f"{e.name} 켤까요? '응' 또는 '아니'로 말씀해 주세요.")
            return True
        if typ == "steam_store":
            if is_yes(text):
                actions.open_url(app_finder.steam_store_url(pd["query"]))
                self._say("스팀 상점에서 찾아 놨어요.")
                return True
            if is_no(text):
                self._say("알겠어요.")
                return True
            return False
        if typ == "kakao_topic":
            if is_no(text):
                self._say("알겠어요, 안 보낼게요.")
                return True
            self._draft_kakao(pd["to"], text)
            return True
        if typ == "update_apply":
            if is_yes(text) or (_has_word(text, "적용", "해 줘", "해줘", "지금") and _go_ahead(text)):
                self._say("적용할게요. 잠깐 꺼졌다 켜질게요.")
                time.sleep(2.5)
                self.request_update_restart()
            else:
                self._say("알겠어요. 쉬고 있을 때 알아서 적용할게요.")
            return True
        if typ == "mail_confirm":
            if time.time() > pd["until"]:
                self._say("시간이 지나서 보내지 않았어요. 메일 창은 그대로 있어요.")
                return True
            if (flipped_to_yes(text) or (is_yes(text) or wants_send(text)) and self._alt_disagrees(text)) \
                    and not pd.get("reasked"):
                pd["reasked"] = True             # '아니 보내 줘' — 뒤집은 말: 바로 보내지 않고 한 번 더 물음
                pd["until"] = max(pd["until"], time.time() + 30)
                self.pending = pd
                self._say("보낼까요? '보내 줘' 또는 '취소'로 한 번만 더 말씀해 주세요.")
                return True
            if is_no(text):
                self._say("안 보냈어요. 메일 창은 그대로 둘게요.")
                return True
            if is_hold(text):
                pd["until"] = max(pd["until"], time.time() + 30)
                self.pending = pd
                self._say("네, 기다릴게요. 보낼 때 '보내 줘'라고 해 주세요.")
                return True
            if is_yes(text) or wants_send(text):
                if actions.send_mail_in_browser(pd["app"]):
                    self._say("메일 보냈어요.")
                else:
                    self._say("메일 쓰기 창이 앞에 없어서 보내지 않았어요. 그 창을 띄우고 다시 '보내 줘'라고 해 주세요.")
                    pd["until"] = time.time() + 30
                    self.pending = pd
                return True
            self._say("보내지 않았어요. 메일 창은 그대로 있어요.")
            return True
        if typ == "kakao_confirm":
            if time.time() > pd["until"]:
                self._say("시간이 지나서 보내지 않았어요.")
                return True
            if (flipped_to_yes(text) or (is_yes(text) or wants_send(text)) and self._alt_disagrees(text)) \
                    and not pd.get("reasked"):
                pd["reasked"] = True
                pd["until"] = max(pd["until"], time.time() + 30)
                self.pending = pd
                self._say("보낼까요? '보내 줘' 또는 '취소'로 한 번만 더 말씀해 주세요.")
                return True
            if is_no(text):
                self._say("안 보냈어요.")
                return True
            if is_hold(text):
                pd["until"] = max(pd["until"], time.time() + 30)
                self.pending = pd
                self._say("네, 기다릴게요. 보낼 때 '보내 줘'라고 해 주세요.")
                return True
            if is_yes(text) or wants_send(text):
                try:
                    kakao.send(pd["room"], pd["text"])
                    self._say(f"{pd['room']} 님께 보냈어요.")
                except kakao.KakaoError as e:
                    self._say(kakao.MESSAGES.get(e.code, "보내지 못했어요."))
                except Exception:  # noqa: BLE001
                    log.exception("카톡 보내기 실패")
                    self._say("카톡을 보내지 못했어요.")
                return True
            if pd.get("asked", 0) >= 1:
                self._say("보내지 않았어요.")
                return True
            pd["asked"] = pd.get("asked", 0) + 1
            self.pending = pd
            self._say("'보내 줘' 또는 '취소'로 말씀해 주세요.")
            return True
        if typ == "screen_ai_ok":
            if is_yes(text):
                self.settings["control_gemini_ok"] = True
                save_settings(self.settings)
                if pd.get("ask"):
                    self._screen_ask(pd["mode"], pd.get("lang", ""), pd["phrase"], fg=pd.get("fg"))
                    return True
                self._start_agent(pd["goal"], pd["phrase"], recipe=pd.get("recipe"))
                return True
            if is_no(text):
                self.settings["control_gemini_ok"] = False
                save_settings(self.settings)
                if pd.get("ask"):
                    self._screen_ask(pd["mode"], pd.get("lang", ""), pd["phrase"], fg=pd.get("fg"))
                    return True
                if [r for r in computer_agent.routes(self.settings) if r != "gemini"]:
                    self._start_agent(pd["goal"], pd["phrase"], recipe=pd.get("recipe"))
                else:
                    self._say("알겠어요. 화면을 보낼 다른 AI 가 없어서 지금은 못 해요. "
                              "설정의 대답 AI 탭에서 Claude Pro 를 켜면 그걸로 할게요.")
                return True
            return False
        if typ == "agent_more":
            if is_no(text) or _has_word(normalize(text), "그만", "취소", "됐어"):
                self._say("알겠어요, 거기서 멈출게요.")
                return True
            hint = f"앞서 '{pd['q']}' 하고 물었더니 사용자가 '{text}' 라고 답했어요. 화면을 보고 이어서 해 주세요."
            self._start_agent(pd["goal"], pd["phrase"], recipe=pd.get("recipe"), hint=hint,
                              done_steps=pd.get("steps"))
            return True
        if typ == "memo_forget_ask":
            if is_no(text):
                self._say("그대로 둘게요.")
                return True
            word = re.sub(r"\s*(메모|거|것)?\s*(요|을|를|은|는)?\s*(지워|삭제)?\s*(줘|주세요)?$", "",
                          re.sub(r"^(클로드|클로드야)\s*", "", text.strip(" .?!"))).strip()
            if not word or len(word) > 30:
                return False
            last = bool(re.fullmatch(r"(방금|아까|마지막|최근)\s*(거|것|꺼)?", word))
            self._forget_recipe({"last": True} if last else {"phrase": word})
            return True
        if typ == "recipe_forget_all":
            if is_yes(text):
                n = recipes.forget_all()
                h = history.clear()
                import convo_memory
                convo_memory.clear()
                self._say("기억을 다 지웠어요." if (n or h) else "지울 기억이 없었어요.")
                return True
            if is_no(text):
                self._say("그대로 둘게요.")
                return True
            return False
        if typ == "history_forget":
            if is_yes(text) or (_has_word(normalize(text), "지워", "삭제") and _go_ahead(text)):
                n = history.clear()
                import convo_memory
                convo_memory.clear()
                self._say(f"최근 기록 {n}개를 지웠어요.")
                return True
            if is_no(text):
                self._say("그대로 둘게요.")
                return True
            return False
        if typ == "recall_pick":
            picks = pd["items"]
            t2 = normalize(text)
            idx = None
            for i, w in enumerate(("첫", "두", "세")):
                if w in t2 or str(i + 1) in t2:
                    idx = i
            if idx is None:
                for i, d in enumerate(picks):
                    if similarity(t2, normalize(history.label(d))) > 0.6 or normalize(d.get("title", "")) in t2:
                        idx = i
            if idx is not None and idx < len(picks):
                self._replay(picks[idx], text, False)
                return True
            if is_no(text):
                self._say("알겠어요.")
                return True
            return False
        if typ == "youtube_next":
            if is_yes(text) or (_has_word(normalize(text), "다음", "바꿔") and _go_ahead(text)):
                vid, title = pd["rest"][0]
                url = "https://www.youtube.com/watch?v=" + vid
                actions.last_video = url
                actions.open_youtube(url)
                self._remember("youtube", text, pd["query"], url, {"play": True})
                self._say(f"{title[:30]}로 바꿨어요.")
                return True
            if is_no(text) or _has_word(normalize(text), "맞아", "이거"):
                self._say("네, 그대로 둘게요.")
                return True
            return False
        if typ == "youtube_ask":
            if is_yes(text) or (_has_word(normalize(text), "찾아", "검색") and _go_ahead(text)):
                actions.youtube(pd["query"])
                self._say(f"유튜브에서 {pd['query']} 찾았어요.")
                return True
            if is_no(text):
                self._say("알겠어요.")
                return True
            return False
        if typ == "stt_switch":
            if is_yes(text) or ("바꿔" in normalize(text) and _go_ahead(text)):
                self._switch_stt(pd["size"])
                return True
            if is_no(text) or pd.get("asked", 0) >= 1:
                self._say("그대로 둘게요.")
                return True
            pd["asked"] = pd.get("asked", 0) + 1
            self.pending = pd
            self._say("'응' 또는 '아니'로 말씀해 주세요.")
            return True
        if typ == "game_choose":
            for g in pd["games"]:
                for n in [g["name"]] + g.get("aliases", []):
                    if normalize(n) and (normalize(n) in normalize(text) or similarity(n, text) > 0.8):
                        self._launch_app(g)
                        return True
            if is_no(text):
                self._say("알겠어요.")
                return True
            self._find_and_launch(text)
            return True
        if typ == "reminder_ask":
            pr = parse_reminder(text)
            if pr:
                label = pr.label if pr.label not in ("알림", "") else (parse_reminder(pd["request"] + " 1분 뒤") or pr).label
                self._set_reminder(pr.due, label if label != "알림" else pr.label, pr.kind, pr.repeat)
                return True
            if is_no(text):
                self._say("알겠어요.")
                return True
            return False
        if typ == "propose_learn":
            if is_yes(text):
                self._draft_learn(pd["request"])
                return True
            if is_no(text):
                self._say("알겠어요.")
                return True
            return False
        if typ == "learn_confirm":
            if is_yes(text):
                learned_store.add(pd["command"])
                self._say(f"저장했어요. 이제 {learned_store.describe(pd['command'])}라고 하시면 돼요.")
                return True
            self._say("저장하지 않았어요.")
            return True
        return False

    # ------------------------------------------------------------ Claude
    def _no_key(self) -> None:
        self._say("대답할 AI 가 아직 연결돼 있지 않아요. 설정의 대답 AI 탭에서 Gemini 키를 넣거나 Claude Pro 를 켜 주세요.")

    def _chat(self, text: str, follow_up: bool, context: str = "", query: str = "", record: bool = True,
              _retried: bool = False) -> None:
        """AI 에게 묻고 대답을 말함. '잠시만요' 뒤에는 반드시 대답이나 안내가 나옴.

        context: 미리 가져온 검색 자료. query: 너무 오래 걸리면 브라우저로 열어 줄 검색어."""
        if not self.brain.available:
            self._no_key()
            return
        self.ui.show("thinking", user_text=text)
        spoken = ""
        if hasattr(self.brain, "chat_stream"):
            state: dict = {}
            filler = self.settings.get("filler_phrase", "잠시만요") or None
            cancel = getattr(self.brain, "cancel", None)
            spoken = self.speaker.say_stream(
                self.brain.chat_stream(text, follow_up, state, context=context) if context
                else self.brain.chat_stream(text, follow_up, state),
                on_sentence=lambda so_far: self.ui.show("speaking", user_text=self._by_label(text, state),
                                                        reply=so_far),
                filler=filler, filler_after=float(self.settings.get("filler_after_sec", 1.8)) + (1.0 if follow_up else 0.0),
                status=self.settings.get("status_phrase", "찾는 중이에요. 조금만 더 기다려 주세요."),
                status_after=float(self.settings.get("status_after_sec", 8)),
                give_up_after=float(self.settings.get("answer_timeout_sec", 30)),
                on_give_up=cancel.set if cancel is not None else None)
            act = state.get("action", "none")
            if getattr(self.speaker, "timed_out", False):
                self._timed_out(text, query, spoken)
                return
            if act == "search" and not (spoken or "").strip():
                q = (state.get("search") or "").strip() or self._search_words(text)
                if not context and not _retried:
                    log.info("AI 가 찾아보고 대답하겠다고 함: %r -> %r", text, q)
                    self._web_answer(q, text, follow_up)
                else:
                    self._say("찾아본 자료로는 확실히 모르겠어요.")
                return
            if act == "ignore" and not spoken:
                if not follow_up:
                    # "클로드"라고 부르고 한 말은 무조건 나한테 한 말
                    if not _retried:
                        log.info("부르고 한 말인데 AI 가 무시하려 해서 한 번 다시 물음: %r", text)
                        self._chat("(\"클로드\"라고 부르고 한 말이니 꼭 대답해 줘) " + text, False, context=context,
                                   query=query, record=record, _retried=True)
                    else:
                        self._say("네, 다시 한 번 말씀해 주세요.")
                        self._extend()
                    return
                # 이어듣기 중 다른 사람과 한 말 같으면: 소리 내지 않고 끝냄 (같은 안내를 되풀이하지 않음).
                # '잠시만요'까지 했으면 말없이 사라지지 않게 노치에만 잠깐 글로 남김
                # 예전엔 여기서 바로 대화를 끝내서, 혼잣말 한 번에 주고받기가 끊겼음.
                # 이제는 대답만 안 하고 계속 듣되, 그 말 때문에 늘린 시간은 되돌림. 두 번 연속이면 끝냄.
                self._timing = None
                self._ignored = getattr(self, "_ignored", 0) + 1
                self._undo_extend()
                if self._gate().note_other(text):
                    self._ignored = 2
                if getattr(self.speaker, "filler_said", False):
                    self.ui.show("listening", reply="제게 하신 말씀이 아닌 것 같아서 넘어갔어요")
                else:
                    self.ui.show("listening")
                if self._ignored >= 2:
                    log.info("이어듣기 중 나한테 한 말이 아닌 게 두 번이라 조용히 끝냄: %r", text)
                    self._ignored = 0
                    self._end_conversation(silent=True)
                else:
                    log.info("이어듣기 중 나한테 한 말이 아닌 것 같아 대답 없이 계속 들음: %r", text)
                return
            if (spoken or "").strip():
                self._ignored = 0
                self._gate().addressed_now()
            if record and (spoken or "").strip() and act not in ("ignore", "end"):
                self._remember("chat", text, text, "", {"answer": spoken.strip()[:400]})
            if not (spoken or "").strip() and act != "computer":
                # 대답이 하나도 안 왔으면: 이유를 말하고, 질문이면 검색 결과라도 열어 줌 (다음 방법)
                log.warning("AI 대답이 비어 있음: %r", text)
                if query or re.search(r"(검색|찾아|알아봐|뉴스|날씨|가격|시세)", text):
                    q = (query or self._search_words(text)).strip()
                    actions.web_search(q, "google")
                    self._say("AI 가 대답을 주지 않아서, 대신 검색 결과를 브라우저에 열어 뒀어요.")
                else:
                    self._say("AI 가 대답을 주지 않았어요. 다시 말씀해 주세요.")
            self._extend()
        else:
            res = self.brain.chat(text, follow_up)
            act = res.get("action", "none")
            if act == "ignore" and not follow_up:
                act = "none"  # 부르고 한 말은 무조건 나한테 한 말
                res = {"speech": res.get("speech") or "네, 다시 한 번 말씀해 주세요.", "action": "none"}
            if act == "ignore":
                log.info("나한테 한 말이 아닌 것 같아서 대화를 끝냄: %r", text)
                self._end_conversation(silent=True)
                return
            spoken = res.get("speech", "")
            self._say(spoken)
        if act == "end":
            self._end_conversation()
        elif act == "computer":
            if _ASK_RE.search(text):
                log.info("검색·질문이라 화면 조작으로 보내지 않음: %r", text)
            elif not self._launch_instead(text):
                self._start_agent(text, text, announced=bool((spoken or "").strip()))
        elif act == "propose_learn":
            self.pending = {"type": "propose_learn", "request": text}

    def _timed_out(self, text: str, query: str, spoken: str) -> None:
        """AI 대답이 너무 늦을 때: 기다리게 두지 않고 검색 결과를 브라우저로 열어 줌."""
        q = (query or self._search_words(text)).strip()
        if q:
            actions.web_search(q, "google")
            self._say("대답이 너무 늦어져서 그만 기다릴게요. 대신 검색 결과를 브라우저에 열어 뒀어요."
                      if not spoken else "나머지는 너무 늦어져서 검색 결과를 브라우저에 열어 뒀어요.")
        else:
            self._say("대답이 너무 늦어져서 그만 기다릴게요. 다시 말씀해 주세요.")
        self._extend()

    @staticmethod
    def _search_words(text: str) -> str:
        t = re.sub(r"\s*(좀\s*)?(검색|찾아|알아)\s*(해)?\s*(서|가지고|보고|봐서)?\s*.*$", "", text)
        t = re.sub(r"\s*(알려|말해|가르쳐|설명해)\s*(줘|줄래|주세요|줄 수 있어)?\??$", "", t)
        return t.strip(" ?.") or text.strip(" ?.")

    def _web_answer(self, query: str, text: str, follow_up: bool) -> None:
        """'○○ 검색해서 알려줘': 뉴스·위키를 3초 안에 먼저 가져와서 AI 가 그걸로 바로 대답."""
        import web_lookup
        if not self.brain.available:
            actions.web_search(query, "google")
            self._say(f"{query} 검색 결과를 브라우저에 열었어요.")
            return
        self.ui.show("thinking", user_text=text, reply="찾는 중")
        try:
            found = web_lookup.lookup(query, budget=float(self.settings.get("lookup_budget_sec", 3)),
                                      home_city=self.settings.get("home_city") or "서울")
            ctx = found.as_text()
        except Exception:
            log.exception("빠른 검색 실패")
            ctx = ""
        log.info("빠른 검색 %r: 자료 %d자", query, len(ctx))
        self._remember("web_answer", text, query, query)
        self._chat(text, follow_up, context=ctx or "", query=query, record=False)

    def _image(self, query: str, text: str, follow_up: bool, ask: bool) -> None:
        """'○○ 사진 보여줘' / '○○ 어떻게 생겼어': 노치 아래에 사진을 띄우고, 물어본 거면 말로도 대답."""
        import web_lookup
        show = getattr(self.ui, "show_images", None)
        self.ui.show("thinking", user_text=text, reply="사진 찾는 중")
        imgs: list = []
        if show:
            try:
                imgs = web_lookup.fetch_images(query, n=3)
            except Exception:
                log.exception("사진 찾기 실패")
        self._remember("image", text, query, query)
        if imgs:
            show(imgs, caption=query, seconds=float(self.settings.get("image_seconds", 15)))
        else:
            from urllib.parse import quote
            actions.open_url("https://www.google.com/search?tbm=isch&q=" + quote(query))
        if ask and self.brain.available:
            ctx = ""
            try:
                ctx = web_lookup.lookup(query, budget=2.5).as_text()
            except Exception:
                pass
            self._chat(text, follow_up, context=ctx, query=query, record=False)
        elif imgs:
            self._say(f"{query} 사진이에요. 닫을 땐 '닫아'라고 해 주세요.")
        else:
            self._say(f"사진을 바로 못 가져와서 {query} 이미지 검색을 브라우저에 열었어요.")

    @staticmethod
    def _by_label(text: str, state: dict) -> str:
        """Claude 가 아닌 AI 가 대답하면 노치의 질문 줄 끝에 작게 표시."""
        by = state.get("by")
        return f"{text}  · {by} 답변" if by and by != "Claude" else text

    def _draft_learn(self, request: str) -> None:
        if not self.brain.available:
            self._no_key()
            return
        self.ui.show("thinking", user_text=request)
        draft = self.brain.draft_command(request)
        if not draft:
            self._say("명령을 만들지 못했어요. 조금 다르게 말씀해 주시겠어요?")
            return
        if not draft.get("feasible"):
            self._say(draft.get("confirm_speech") or "그건 명령으로 만들기 어려워요.")
            return
        self.pending = {"type": "learn_confirm", "command": draft}
        self._say(draft.get("confirm_speech") or "이렇게 저장할까요?")

    # ------------------------------------------------------------ 말하기/대화 상태
    @staticmethod
    def _plain_text(topic: str) -> str:
        """Claude 없이 쓸 때: '오늘 늦는다고' -> '오늘 늦는다'."""
        t = re.sub(r"(다|라)고$", r"\1", topic.strip())
        t = re.sub(r"(이)?라고$", "", t).strip()
        return t

    def _draft(self, kind: str, to: str | None, topic: str) -> dict:
        draft = None
        if topic and self.brain.available and hasattr(self.brain, "draft_message"):
            self.ui.show("thinking", reply="글 쓰는 중")
            draft = self.brain.draft_message(kind, to, topic)
        if not draft or not draft.get("body"):
            draft = {"subject": topic[:30], "body": self._plain_text(topic)}
        return draft

    def _draft_kakao(self, to: str, topic: str) -> None:
        room = kakao.resolve_room(to, self.settings.get("kakao_names"))
        body = self._draft("kakao", to, topic)["body"]
        if not body:
            self._say("보낼 내용을 같이 말씀해 주세요.")
            return
        sec = float(self.settings.get("kakao_confirm_sec", 40))
        self.pending = {"type": "kakao_confirm", "room": room, "text": body, "until": time.time() + sec}
        self._say(f"{room} 님께 이렇게 보낼게요. {body} 보낼까요?",
                  display=f"카톡 → {room}\n“{body}”\n'보내 줘' 하면 보내요")

    def _compose_mail(self, to: str | None, topic: str) -> None:
        addr = actions.lookup_contact(to, self.settings.get("contacts")) if to else None
        d = self._draft("mail", to, topic)
        actions.compose_mail(addr or "", d["subject"] or (topic[:30] if topic else ""), d["body"],
                             self.settings.get("mail_app", "gmail"))
        app = self.settings.get("mail_app", "gmail")
        if to and addr and app in ("gmail", "outlook") and d["body"]:
            sec = float(self.settings.get("mail_confirm_sec", 60))
            self.pending = {"type": "mail_confirm", "app": app, "until": time.time() + sec}
            self._say(f"{to} 님께 보낼 메일이에요. 제목은 {d['subject']}. {d['body']} 보낼까요?",
                      display=f"메일 → {to} ({addr})\n제목: {d['subject']}\n'보내 줘' 하면 보내요")
        elif to and addr:
            self._say(f"{to} 님께 보낼 메일을 써 뒀어요. 확인하고 보내기만 누르세요.",
                      display=f"메일 → {to} ({addr})\n확인하고 보내기만 누르세요")
        elif to:
            self._say(f"메일을 써 뒀어요. {to} 님 주소가 주소록에 없어서 받는 사람 칸은 비워 뒀어요.")
        else:
            self._say("메일을 써 뒀어요. 받는 사람 칸은 비워 뒀어요.")

    # ------------------------------------------------------------ 받아쓰기 비교
    def _start_bench(self) -> None:
        if self.bench and self.bench.running:
            self._say("받아쓰기 비교는 지금 재는 중이에요. 끝나면 알려 드릴게요.")
            return
        self.pending = None
        self.bench = stt_bench.Session()
        n = len(self.bench.sentences)
        self._say(f"받아쓰기 비교를 시작할게요. 제가 읽는 문장 {n}개를 하나씩 따라 말해 주세요. "
                  "그만하려면 '그만'이라고 하세요.")
        self._bench_ask()

    def _bench_ask(self, again: bool = False) -> None:
        b = self.bench
        if not b:
            return
        line = f"한 번 더 또렷하게 말해 주세요. {b.current()}" if again else b.prompt()
        b.asked_at = time.time()
        self._say(line, keep_ui="listening", display=f"따라 말하기 {b.index + 1}/{len(b.sentences)}\n{b.current()}")
        b.asked_at = time.time()

    def _bench_segment(self, seg: Segment) -> None:
        b = self.bench
        self._extend()
        if any(w in normalize(seg.text) for w in stt_bench.STOP_WORDS) and len(normalize(seg.text)) <= 8:
            self.bench = None
            self._say("받아쓰기 비교를 그만둘게요.")
            return
        if not b.add(seg.clean_audio(), seg.audio):
            self._bench_ask(again=True)
            return
        if not b.done:
            self._bench_ask()
            return
        b.running = True
        self._say("다 받았어요. 이제 받아쓰기 모델들로 재 볼게요. 처음 쓰는 모델은 파일을 받느라 몇 분 걸릴 수 있어요. "
                  "그동안 다른 일 시키셔도 돼요.")
        self._end_conversation(silent=True)
        threading.Thread(target=self._run_bench, args=(b,), daemon=True, name="stt-bench").start()

    def _run_bench(self, b) -> None:
        current = self.settings.get("whisper_model", "small") if self.stt else None
        reuse = {current: self.stt} if self.stt and self.stt.ready.is_set() else {}
        out = data_dir() / "stt_bench"
        try:
            out.mkdir(parents=True, exist_ok=True)
            stt_bench.save_clips(out, b.clips, getattr(b, "agc", None))
            results = stt_bench.run(b.clips, stt_bench.candidates(current), out, reuse=reuse,
                                    extra=self._bench_extra(), agc_clips=getattr(b, "agc", None),
                                    names=self._names_for_fix())
            best = stt_bench.pick_best(results)
            line = stt_bench.summary_line(results, best, current)
        except Exception:  # noqa: BLE001
            log.exception("받아쓰기 비교 실패")
            self.bench = None
            self._say("받아쓰기 비교를 하다가 오류가 났어요.")
            return
        self.bench = None
        if best and best.size != current and not best.size.startswith("deepgram"):
            self.pending = {"type": "stt_switch", "size": best.size}
        self._say(line, display=line + "\n자세한 결과: stt_bench 폴더의 stt_benchmark.csv")
        if self.pending:
            self.ui.show("listening")
        else:
            self._end_conversation(silent=True, keep_ui=True)

    def _bench_extra(self) -> dict:
        """이미 쓰고 있는 딥그램도 같은 녹음으로 비교 (원래 소리 / 자동 음량 소리 / 힌트 없이).
        딥그램을 이미 쓰는 경우에만 (새로 PC 밖으로 보내는 건 없음)."""
        dg = getattr(self, "cloud", None)
        if dg is None or not hasattr(dg, "transcribe"):
            return {}

        class NoTerms:
            def transcribe(_self, audio):
                keep = dg._terms_getter
                try:
                    dg._terms_getter = lambda: []
                    return dg.transcribe(audio)
                finally:
                    dg._terms_getter = keep
        return {"deepgram": dg, "deepgram-agc": dg, "deepgram-noterms": NoTerms()}

    def _names_for_fix(self) -> list[str]:
        try:
            return list(dict.fromkeys(self._stt_terms()))
        except Exception:  # noqa: BLE001
            return []

    def _switch_stt(self, size: str) -> None:
        self.settings["stt_engine"], self.settings["whisper_model"] = "whisper", size
        try:
            save_settings(self.settings)
        except Exception:  # noqa: BLE001
            log.exception("설정 저장 실패")
        self._say(f"{stt_bench.euro(stt_bench.label(size))} 바꿀게요. 준비되는 동안은 지금 것으로 들어요.")

        def load():
            new = WhisperSTT(size)
            new.load()
            if new.ready.is_set():
                self.stt = new
                log.info("받아쓰기 모델을 %s(으)로 바꿈", size)
        threading.Thread(target=load, daemon=True, name="stt-switch").start()

    # ------------------------------------------------------------ 화면 직접 조작
    def _screen_routes(self) -> list[str]:
        routes = computer_agent.routes(self.settings)
        if self.settings.get("control_gemini_ok") is False:
            routes = [r for r in routes if r != "gemini"]
        return routes

    def _launch_instead(self, text: str) -> bool:
        """화면을 뒤지기 전에: 이 PC 에 설치된 프로그램·게임·CurseForge 인스턴스 이름이 분명하면 바로 켬.
        (지훈 2026-12-14 '더지랜드' 를 시작 메뉴·탐색기로 찾아다님 -> 앱 목록에서 먼저 찾기)"""
        import commands as _cmds
        name, had_verb = _cmds._strip_verbs(normalize(text), _cmds._OPEN_VERBS)
        name = re.sub(r"\s*(을|를|좀)$", "", _cmds._strip_filler(name)).strip()
        if not name or (not had_verb and len(name.split()) > 3) or len(name) > 30:
            return False
        try:
            found = app_finder.resolve(name, self.settings, use_ai=False)
        except Exception:  # noqa: BLE001
            log.exception("앱 목록에서 찾기 실패")
            return False
        e = found.entry
        if not e or not found.sure:
            return False
        log.info("화면 조작 대신 바로 켬: %r -> %s (%s)", text, e.name, found.how)
        ok = actions.launch(e.target)
        if ok is False:
            return False
        if found.how != "remembered":
            app_finder.remember(name, e)
        self._remember("open_app", name, app_finder.say_name(e), str(e.target))
        self._say(app_finder.launch_line(e, True))
        self._quiet_if_game(e.target)
        return True

    def _start_agent(self, goal: str, phrase: str, recipe: dict | None = None, announced: bool = False,
                     hint: str = "", done_steps: list | None = None) -> None:
        if not self.settings.get("computer_control", True):
            self._say("화면 직접 조작이 꺼져 있어요. 설정에서 켜 주시면 할 수 있어요.")
            return
        if self.agent:
            self._say("지금 다른 화면 작업 중이에요. 끝나면 말씀해 주세요.")
            return
        routes = self._screen_routes()
        if not routes:
            self._say("화면을 볼 수 있는 AI 가 연결돼 있지 않아요. 설정의 대답 AI 탭에서 Gemini 키를 넣거나 Claude Pro 를 켜 주세요.")
            return
        if routes[0] == "gemini" and self.settings.get("control_gemini_ok") is None:
            self.pending = {"type": "screen_ai_ok", "goal": goal, "phrase": phrase, "recipe": recipe}
            self._say("화면 사진을 Gemini 에 보내서 보게 해야 해요. 무료 Gemini 는 보낸 내용을 제품 개선에 쓸 수 있어요. "
                      "그래도 Gemini 로 할까요?")
            return
        skip = {"gemini"} if self.settings.get("control_gemini_ok") is False else set()

        def model(settings, g, shot, history, fg, h):
            return computer_agent.ask_model(settings, g, shot, history, fg, h, skip=skip)

        agent = computer_agent.Agent(
            goal, self.settings, say=self._say, confirm=self._agent_confirm, hint=hint, model=model,
            on_step=lambda st: self.ui.show("thinking", user_text=goal,
                                            reply=progress_line(st.get("_n"), 0, st.get("label") or st.get("type"))))
        self.agent = agent
        if not announced:
            self._say("화면 보면서 해 볼게요.", keep_ui="thinking")
        threading.Thread(target=self._run_agent, args=(agent, phrase, recipe, done_steps or []),
                         daemon=True, name="computer-agent").start()

    def _run_agent(self, agent, phrase: str, recipe: dict | None, done_steps: list) -> None:
        try:
            res = agent.run()
        except Exception:  # noqa: BLE001
            log.exception("화면 조작 실패")
            res = computer_agent.Result(status="failed", message="화면 작업 중에 오류가 났어요.")
        finally:
            self.agent = None
            self._agent_q = None
        msg = (res.message or "").strip() or {"done": "다 했어요.", "ask": "어떻게 할까요?"}.get(
            res.status, "화면 작업을 끝내지 못했어요.")
        if res.status == "done":
            steps = done_steps + res.steps
            if recipe and res.steps:
                recipes.update(recipe, steps)
                msg += " 기억해 둔 순서도 고쳐 뒀어요."
            elif recipe:
                recipes.mark_used(recipe)
            elif steps and self.settings.get("remember_actions", True):
                recipes.remember(phrase, steps, agent.goal)
                msg += " 다음부터는 바로 할게요."
        elif res.status == "ask":
            self.pending = {"type": "agent_more", "goal": agent.goal, "phrase": phrase, "q": msg,
                            "recipe": recipe, "steps": done_steps + res.steps}
        log.info("화면 조작 끝: %s %s", res.status, res.message)
        self._say(msg)
        self._after_reply()

    def _agent_confirm(self, question: str, wait: float = 30.0) -> bool:
        """화면 조작 스레드에서 부름. 말로 묻고 '응'을 기다림. 대답이 없으면 안 함."""
        q = {"event": threading.Event(), "answer": None}
        self._agent_q = q
        self._say(question, keep_ui="listening")
        self._extend()
        ok = q["event"].wait(wait)
        self._agent_q = None
        if not ok:
            self._say("대답이 없어서 하지 않았어요.")
            return False
        return bool(q["answer"])

    def _agent_segment(self, seg: Segment) -> None:
        """화면 조작 중에 들린 말: 확인 대답이거나 '그만'."""
        self._extend()
        text = self._transcribe(seg)
        w = find_wake(text, self._wake_words(), 0.7)
        if w:
            text = w[0] or text
        n = normalize(text)
        if not n:
            return
        log.info("화면 조작 중 들림: %r", text)
        q = self._agent_q
        if _has_word(n, "그만", "멈춰", "취소", "중지", "스톱", "스탑"):
            if q:
                q["answer"] = False
                q["event"].set()
            if self.agent:
                self.agent.stop.set()
            self._say("멈출게요.")
            return
        if q:
            if is_yes(text) or _has_word(n, "진행", "해 줘", "해줘", "눌러"):
                q["answer"] = True
                q["event"].set()
            elif is_no(text):
                q["answer"] = False
                q["event"].set()
            else:
                self._say("'응' 또는 '아니'로 말씀해 주세요.", keep_ui="listening")
            return
        self._say("화면 작업 중이에요. 그만하려면 '그만'이라고 해 주세요.", keep_ui="thinking")

    def _start_recipe(self, r: dict, phrase: str) -> None:
        if self.agent:
            self._say("지금 다른 화면 작업 중이에요.")
            return
        stop = threading.Event()
        holder = computer_agent.Agent(r.get("goal") or phrase, self.settings, say=self._say,
                                      confirm=self._agent_confirm, model=lambda *a, **k: (None, ""))
        holder.stop = stop
        self.agent = holder   # 다시 하는 동안에도 '그만'을 받음
        self.ui.show("thinking", user_text=phrase, reply="기억해 둔 순서로 하는 중")
        threading.Thread(target=self._run_recipe, args=(r, phrase, stop), daemon=True,
                         name="recipe").start()

    def _run_recipe(self, r: dict, phrase: str, stop) -> None:
        try:
            ok, done, why = recipes.replay(
                r, self._agent_confirm, stop,
                on_step=lambda n, total, label: self.ui.show(
                    "thinking", user_text=phrase, reply=progress_line(n, total, label)))
        except Exception:  # noqa: BLE001
            log.exception("기억한 순서 실패")
            ok, done, why = False, [], "오류"
        self.agent = None
        self._agent_q = None
        goal = r.get("goal") or phrase
        if stop.is_set():
            self._say("멈췄어요.")
            return
        if why in ("확인 안 받음",):
            self._say("알겠어요, 거기서 멈췄어요.")
            return
        if why == "직접 하실 단계":
            self._say("여기서부터는 지훈님이 직접 해 주셔야 해요.")
            return
        can_check = bool(self._screen_routes()) and self.settings.get("recipe_verify", True)
        if ok and not can_check:
            recipes.mark_used(r)
            self._say("했어요.")
            self._after_reply()
            return
        if ok:
            hint = "기억해 둔 순서를 방금 그대로 다시 했어요. 화면을 보고 부탁이 이미 이뤄졌으면 바로 done 을 내고, 아니면 마저 해 주세요."
        else:
            hint = f"기억해 둔 순서로 하다가 멈췄어요({why}). 화면을 보고 이어서 해 주세요."
            if not can_check:
                self._say(f"기억해 둔 순서대로 못 했어요. {why}.")
                return
        self._start_agent(goal, phrase, recipe=r, announced=True, hint=hint, done_steps=done)

    # ------------------------------------------------------------ 대화·실행 기억 (이 PC 안에만)
    def _remember(self, kind: str, said: str, title: str = "", target: str = "", extra: dict | None = None) -> None:
        try:
            history.add(kind, said, title, target, extra, settings=self.settings)
        except Exception:  # noqa: BLE001
            log.exception("기록 실패")

    def _recall(self, p: dict, text: str, follow_up: bool) -> None:
        r = history.Recall(when=p.get("when", ""), kinds=tuple(p.get("kinds") or ()), words=p.get("words", ""),
                           ask=bool(p.get("ask")))
        if not history.enabled(self.settings):
            self._say("기록 남기기가 꺼져 있어서 기억나는 게 없어요. 설정에서 켤 수 있어요.")
            return
        found = history.find(r)
        if not found and r.when:
            found = history.find(history.Recall(when="", kinds=r.kinds, words=r.words, ask=r.ask))
            if found:
                log.info("%s 기록이 없어서 가장 최근 것으로", r.when)
        if not found:
            when = {"아까": "최근에", "": ""}.get(r.when, r.when)
            self._say(f"{when} 그런 기록이 없어요.".strip())
            return
        if r.ask and (p.get("summary") or (not r.kinds and r.when in ("오늘", "어제")
                                           and r.words.strip() in ("", "내가", "나", "우리"))):
            import convo_memory
            memos = convo_memory.memo_count_today() if r.when != "어제" else 0
            msg = history.day_summary(r.when or "오늘", memos=memos)
            if msg:
                self._say(msg + " 다시 하고 싶은 게 있으면 말씀해 주세요.")
                self.pending = {"type": "recall_pick", "items": found[:3]}
                return
        if r.ask:
            parts = [f"{history.when_said(d)} {history.label(d)}" for d in found[:3]]
            self._say(", ".join(parts) + "이 있어요. 다시 하려면 '첫 번째 다시'처럼 말씀해 주세요."
                      if len(parts) > 1 else parts[0] + "이었어요. 다시 할까요?")
            self.pending = {"type": "recall_pick", "items": found[:3]}
            return
        self._replay(found[0], text, follow_up)

    def _replay(self, d: dict, text: str, follow_up: bool) -> None:
        k, title, target = d.get("kind"), d.get("title", ""), d.get("target", "")
        lab = history.label(d)
        if k == "youtube":
            if target:
                actions.open_youtube(target) if "youtube.com/" in target else actions.open_url(target)
                self._say(f"{lab} 다시 틀었어요.")
            elif d.get("play"):
                played = actions.youtube(title, play=True)
                self._say(f"{lab} 다시 틀었어요." if played else f"유튜브에서 {title} 다시 찾았어요.")
            else:
                actions.youtube(title)
                self._say(f"유튜브에서 {title} 다시 찾았어요.")
        elif k == "search":
            actions.web_search(title, target or "google")
            self._say(f"{title} 다시 검색했어요.")
        elif k == "shop":
            actions.shop(title, target or self.settings.get("shop_default", "쿠팡"))
            self._say(f"{target or '쇼핑'}에서 {title} 다시 찾았어요.")
        elif k == "open_site":
            actions.open_url(target)
            self._say(f"{title} 다시 열었어요.")
        elif k == "open_app":
            self._launch_app({"name": title, "target": target})
        elif k == "web_answer":
            self._web_answer(title, d.get("said") or title, follow_up)
        elif k == "image":
            self._image(title, d.get("said") or title, follow_up, False)
        elif k == "chat":
            ans = d.get("answer", "")
            self._say(("아까 대답은 이랬어요. " + ans) if ans else "그 대답은 기억해 두지 않았어요.")
        else:
            self._say("그건 다시 할 수 없는 기록이에요.")
        if k != "chat":
            self._remember(k, d.get("said", ""), title, target, {kk: d[kk] for kk in ("play",) if kk in d})

    # ------------------------------------------------------------ 화면 보고 답하기
    def _note_window(self) -> None:
        try:
            self._fg_at_wake = sc.foreground()
        except Exception:  # noqa: BLE001
            self._fg_at_wake = None

    def _screen_ask(self, mode: str, lang: str, text: str, fg: dict | None = None) -> None:
        if not self.settings.get("screen_ask", True):
            self._say("화면 보고 답하기가 꺼져 있어요. 설정에서 켤 수 있어요.")
            return
        if fg is None:
            try:
                fg = screen_ask.pick_window(sc.foreground(), self._fg_at_wake)
            except Exception:  # noqa: BLE001
                log.exception("앞 창 알아내기 실패")
                fg = {}
        if screen_ask.sensitive(fg):
            self._say("이 창은 비밀번호나 돈과 관련된 화면 같아서 AI 에 보내지 않을게요.")
            return
        routes = self._screen_routes()
        if not routes:
            self._say("화면을 볼 수 있는 AI 가 연결돼 있지 않아요. 설정의 대답 AI 탭에서 Gemini 키를 넣거나 Claude Pro 를 켜 주세요.")
            return
        if routes[0] == "gemini" and self.settings.get("control_gemini_ok") is None:
            self.pending = {"type": "screen_ai_ok", "ask": True, "mode": mode, "lang": lang, "phrase": text,
                            "fg": fg}
            self._say("화면 사진을 Gemini 에 보내서 보게 해야 해요. 무료 Gemini 는 보낸 내용을 제품 개선에 쓸 수 있어요. "
                      "그래도 Gemini 로 할까요?")
            return
        self.ui.show("thinking", user_text=text, reply="화면 보는 중")
        t0 = time.time()
        try:
            shot = screen_ask.capture(fg)
        except Exception:  # noqa: BLE001
            log.exception("화면 찍기 실패")
            self._say("화면을 찍지 못했어요.")
            return
        log.info("화면 찍음 %dx%d, %.0fms (%s)", shot.width, shot.height, (time.time() - t0) * 1000,
                 fg.get("process", "-"))
        user = screen_ask.question(mode, text, lang, fg)
        state: dict = {"by": ""}
        cancel = getattr(self.brain, "cancel", None)
        if cancel is not None:
            cancel.clear()
        spoken = self.speaker.say_stream(
            screen_ask.answer(self.brain, self.settings, routes, user, shot, state, cancel=cancel),
            on_sentence=lambda so_far: self.ui.show("speaking", user_text=self._by_label(text, state), reply=so_far),
            filler=self.settings.get("filler_phrase", "잠시만요") or None,
            filler_after=float(self.settings.get("filler_after_sec", 1.8)),
            status="화면을 보는 중이에요. 조금만 더 기다려 주세요.",
            status_after=float(self.settings.get("status_after_sec", 8)),
            give_up_after=float(self.settings.get("answer_timeout_sec", 30)),
            on_give_up=cancel.set if cancel is not None else None)
        if getattr(self.speaker, "timed_out", False) and not spoken:
            self._say("화면 대답이 너무 늦어져서 그만 기다릴게요.")
        elif spoken:
            self._remember("screen", text, (fg.get("title") or "")[:60], "", {"answer": spoken.strip()[:400]})
        self._extend()

    def _forget_recipe(self, p: dict) -> None:
        if p.get("all"):
            n, h = len(recipes.load()), history.count()
            if not n and not h:
                self._say("지울 기억이 없어요.")
                return
            self.pending = {"type": "recipe_forget_all"}
            parts = ([f"화면 조작 순서 {n}개"] if n else []) + ([f"최근 기록 {h}개"] if h else [])
            self._say(" 와 ".join(parts).replace(" 와 ", "와 ") + "를 다 지울까요?")
            return
        if p.get("ask"):
            self.pending = {"type": "memo_forget_ask"}
            self._say("어떤 메모를 지울까요? 들어 있는 낱말 하나만 말씀해 주세요.")
            return
        if p.get("last"):
            import convo_memory
            gone = convo_memory.memo_forget_last()
            self._say(f"방금 메모 '{gone[0][:30]}'를 지웠어요." if gone else "지울 메모가 없어요.")
            return
        r = recipes.forget(p.get("phrase"))
        if not r:
            import convo_memory
            gone = convo_memory.memo_forget(p.get("phrase"))
            if len(gone) == 1:
                self._say(f"'{gone[0][:30]}' 메모를 잊었어요.")
            elif gone:
                self._say(f"'{p.get('phrase')}'이 들어간 메모 {len(gone)}개를 잊었어요.")
            else:
                self._say("그런 걸 기억해 둔 게 없어요.")
        else:
            self._say(f"'{r['phrase']}' 하던 순서를 잊었어요. 다음엔 화면을 보고 새로 할게요.")

    def is_idle(self, quiet_sec: float = 60, ignore_sound: bool = False) -> bool:
        """대화 중이 아니고, 말하는 중도 아니고, 한동안 아무 말도 없었는지.
        ignore_sound: 영상·음악처럼 계속 들리는 소리는 무시하고, 비서와 주고받은 게 없었는지만 봄
        (방에 소리가 계속 나면 '조용한 1분'이 안 와서 업데이트가 몇 시간씩 밀리던 문제)."""
        if self.awake or self.pending or self.speaker.speaking.is_set() or not self._q.empty():
            return False
        if self._game_on():
            return False   # 게임 중엔 업데이트로 다시 켜지도 않음
        last = getattr(self.listener, "last_voice", 0) if self.listener else 0
        if ignore_sound:
            return time.time() - last > 2 and time.time() - self._last_activity > quiet_sec
        return time.time() - max(last, self._last_activity) > quiet_sec

    def _say(self, text: str, keep_ui: str | None = None, display: str | None = None) -> None:
        text = strip_ai_tags(text or "")
        if getattr(self, "_collect", None) is not None and text:
            self._collect.append(text)
            return
        if getattr(self, "_remote", None) is not None:
            if text:   # 휴대폰·웹에서 시킨 일: PC 스피커로 말하지 않고 서버로 돌려보냄
                self._remote.append(text)
                self._note_turn("me", text)
            return
        if not text or time.time() < self.speaker.hush_until:
            return   # 방금 말로 멈췄으면 같은 대답의 남은 말은 하지 않음
        self.ui.show(keep_ui or "speaking", reply=display or text)
        self._note_turn("me", text)
        if len(text) > 8:
            self._last_reply = text
        self.speaker.say(text)
        self._extend()

    def _extend(self) -> None:
        self._last_activity = time.time()
        sec = float(self.settings.get("conversation_timeout_sec", 25))
        g = getattr(self, "_addr_gate", None)
        if g is not None and g.chatter():
            sec = min(sec, 12.0)    # 사람끼리 이야기하는 중이면 대답 뒤 짧게만 들음
        self.awake_until = time.time() + sec

    def _hide(self, force: bool = False) -> None:
        """노치 숨기기. 말하는 중이거나 막 말을 마쳤으면 바로 숨기지 않음 (벽 보고 말하는 것처럼 보이지 않게).
        말이 끝나고 linger 초 동안 '듣는 중'으로 남았다가, 그때도 대화가 끝나 있으면 숨김."""
        sp = self.speaker
        speaking = getattr(sp, "speaking", None)
        busy = bool(speaking is not None and speaking.is_set())
        recent = time.time() - float(getattr(sp, "last_spoke_end", 0.0) or 0.0) < self._linger()
        if not force and (busy or recent):
            self._hide_after_speech = True
            return
        self._hide_after_speech = False
        self.ui.hide()

    def _linger(self) -> float:
        return float(self.settings.get("listen_linger_sec", 4.0))

    def _speech_tick(self, now: float) -> None:
        """말이 막 끝났으면 노치를 '듣는 중'으로 바꿔 이어 말할 수 있다는 걸 보여 주고, 미뤄 둔 숨김을 처리."""
        sp = self.speaker
        speaking = getattr(sp, "speaking", None)
        on = bool(speaking is not None and speaking.is_set())
        was = getattr(self, "_was_speaking", False)
        self._was_speaking = on
        if on:
            return
        if was and (self.awake or self.pending):
            self.ui.show("listening")
        if getattr(self, "_hide_after_speech", False) and \
                now - float(getattr(sp, "last_spoke_end", 0.0) or 0.0) >= self._linger():
            self._hide_after_speech = False
            if not self.awake and not self.pending and not self._working:
                self.ui.hide()

    def _end_conversation(self, silent: bool = False, keep_ui: bool = False) -> None:
        self.awake_until = 0
        self.pending = None
        self.brain.reset()
        if not keep_ui:
            self._hide()

    def _watch_timeout(self) -> None:
        while not self._stop.is_set():
            time.sleep(0.5)
            try:
                self._timeout_tick()
            except Exception:  # noqa: BLE001
                log.exception("대화 시간 확인 실패")
            self._notes_tick()

    def _feed_level(self) -> None:
        """마이크 소리 크기를 초당 30번 노치에 넘김 (예전엔 0.5초마다라서 듣는 중에 가만히 있어 보였음)."""
        while not self._stop.is_set():
            lst = self.listener
            if lst is not None:
                try:
                    self.ui.set_level(lst.level)
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(0.033)

    def _work_watch(self, now: float) -> None:
        """부탁을 처리하는 데 오래 걸리면 노치를 '하는 중'으로 붙잡아 두고, 아무 말이 없으면 상황을 알려 줌."""
        if not self._working or self.agent or self.bench:
            return
        quiet = self.speaker.last_spoke_end < self._work_started and not self.speaker.speaking.is_set()
        took = now - self._work_started
        if took > 10 and self._work_warned == 0:
            self._work_warned = 1
            self.ui.show("thinking", reply="아직 하는 중이에요")
        if took > float(self.settings.get("work_status_sec", 20)) and quiet and self._work_warned < 2:
            self._work_warned = 2
            self.ui.show("thinking", reply="아직 하는 중이에요")
            self.speaker.say_async("아직 하는 중이에요. 끝나면 바로 말씀드릴게요.")

    def _timeout_tick(self) -> None:
        now = time.time()
        self._work_watch(now)
        self._speech_tick(now)
        if self.awake_until and now > self.awake_until:
            busy = self.speaker.speaking.is_set() or not self._q.empty() or self._working
            talking = self.listener and (now - self.listener.last_voice) < 2
            if busy or talking:
                self._extend()
                return
            if self.agent:
                self._extend()
                return
            if self.bench and not self.bench.running:
                if now - self.bench.asked_at < 45:
                    self._extend()
                    return
                self.bench = None
                self._say("한동안 말씀이 없어서 받아쓰기 비교를 멈췄어요.")
                return
            log.info("조용해서 대화 종료")
            self._end_conversation()

    # ------------------------------------------------------------ 다른 앱 알림 읽어 주기
    def _known_game_paths(self) -> list[str]:
        try:
            return [str(e.target) for e in app_finder.games()]
        except Exception:  # noqa: BLE001
            return []

    def _game_on(self) -> bool:
        try:
            return self.game.on()
        except Exception:  # noqa: BLE001
            return False

    def _busy(self) -> bool:
        return bool(self.awake or self.pending or self.agent or self.speaker.speaking.is_set()
                    or not self._q.empty() or self._working)

    def _on_note(self, n) -> None:
        """새 알림 하나. 게임 중이면 세기만 하고, 대화 중이면 끝난 뒤에, 아니면 바로 읽음."""
        if self._game_on():
            self.game.hold()
            return
        if n.no_preview and n.app == "카카오톡" and not self.settings.get("kakao_preview_told"):
            self.settings["kakao_preview_told"] = True
            try:
                save_settings(self.settings)
            except Exception:  # noqa: BLE001
                pass
            self._notice_later("카톡 알림에 내용이 안 보여서 누가 보냈는지만 읽을 수 있어요. "
                               "카카오톡 설정의 알림에서 메시지 미리보기를 켜시면 내용도 읽어 드릴게요.")
        with self._note_lock:
            self._note_q.append(n)
        if not self._busy():
            self._flush_notes()

    def _notice_later(self, msg: str) -> None:
        if not self._notice:
            self._notice = msg

    def _flush_notes(self) -> None:
        with self._note_lock:
            items, self._note_q = self._note_q[:3], self._note_q[3:]
            more = len(self._note_q)
            self._note_q = []
        if not items:
            return
        speak = self.settings.get("notify_speak", True)
        for n in items:
            line = n.line()
            self.ui.show("alert", user_text=n.app, reply=line)
            if speak:
                self.speaker.say_local(line)   # 알림 글: 고른 목소리 (설정에서 끄면 PC 안 음성으로만)
            else:
                time.sleep(4)
        if more:
            msg = f"알림이 {more}개 더 있어요. '방금 뭐 왔어'라고 하시면 읽어 드릴게요."
            self.ui.show("alert", reply=msg)
            if speak:
                self.speaker.say(msg)
        if self._notice and not self._busy():
            msg, self._notice = self._notice, None
            self.ui.show("alert", reply=msg)
            self.speaker.say(msg)
        time.sleep(1.0)
        if not self._busy():
            self._hide()

    def _notes_tick(self) -> None:
        """0.5초마다: 게임이 끝났으면 미룬 알림 수를 한 번 말하고, 대화가 끝났으면 쌓인 알림을 읽음."""
        try:
            n = self.game.ended()
        except Exception:  # noqa: BLE001
            n = None
        if n:
            with self._note_lock:
                self._note_q = []      # 게임 중 알림은 하나하나 읽지 않고 개수만 (원하면 "방금 뭐 왔어")
            msg = f"게임하는 동안 알림 {n}개 왔어요. 들으시려면 '방금 뭐 왔어'라고 해 주세요."
            if not self._busy():
                self.ui.show("alert", reply=msg)
                self.speaker.say(msg)
                time.sleep(1.0)
                if not self._busy():
                    self._hide()
            else:
                self._notice_later(msg)
            return
        if self._note_q and not self._busy() and not self._game_on():
            last = getattr(self.listener, "last_voice", 0) if self.listener else 0
            if time.time() - last > 2:
                threading.Thread(target=self._flush_notes, daemon=True, name="notes").start()

    def _notify_read(self, app: str) -> None:
        if not self.settings.get("notify_enabled", True) and not self.notes.recent:
            self._say("알림 읽어 주기가 꺼져 있어요. '알림 읽어 주기 켜 줘'라고 하시면 켤게요.")
            return
        items = self.notes.latest(app, since=time.time() - 6 * 3600, limit=5)
        with self._note_lock:
            self._note_q = [n for n in self._note_q if n not in items]
        where = f"{app} " if app else ""
        if not items:
            self._say(f"최근에 온 {where}알림이 없어요.")
            return
        lines = [n.line() for n in reversed(items)]
        head = f"최근 {where}알림 {len(items)}개예요. " if len(items) > 1 else ""
        text = head + " ".join(x if x.endswith(".") else x + "." for x in lines)
        self.ui.show("speaking", reply=text)
        self.speaker.say_local(text)          # 알림 글: 고른 목소리 (설정에서 끄면 PC 안 음성으로만)
        self._extend()

    # ------------------------------------------------------------ 알림 울림
    def _on_reminder(self, item: dict, late: bool = False) -> None:
        name = self.settings.get("user_name", "")
        who = f"{name}님, " if name else ""
        if item["kind"] == "timer":
            msg = f"{who}{item['label'] if item['label'] != '타이머' else ''} 타이머가 끝났어요.".replace("  ", " ")
        elif late:
            msg = f"{who}컴퓨터가 꺼져 있는 동안 지나간 알림이 있어요. {item['label']}."
        else:
            msg = f"{who}알림이에요. {item['label']}."
        if self._game_on():
            # 게임 중: 직접 맞춘 알림·타이머만 짧게 소리로, 화면에는 아무것도 띄우지 않음
            self.speaker.say(msg)
            return
        self.ui.show("alert", reply=msg)
        self.speaker.say(msg)
        time.sleep(1.5)
        if not self.awake:
            self._hide()
