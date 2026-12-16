"""말하기. 기본은 edge-tts(마이크로소프트 무료 한국어 목소리, 인터넷 필요).
Supertonic 목소리를 고르면 PC 안에서 바로 만들어 말합니다(인터넷 없이, 받아 둔 뒤부터).
Supertonic 이 아직 준비 안 됐으면 선희 목소리로, 인터넷이 안 되면 윈도우 기본 음성(SAPI)으로
대신 말합니다. '띡' 소리는 쓰지 않습니다.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

import supertonic_tts
from config import data_dir
from text_utils import strip_ai_tags

log = logging.getLogger("tts")
CACHE_VER = "v59"   # 바꾸면 인터넷 목소리 파일을 전부 새로 만듦
IS_WIN = sys.platform == "win32"


class Speaker:
    def __init__(self, voice: str = "ko-KR-SunHiNeural", rate: str = "+10%", volume: float = 0.6,
                 pitch: str = "+0Hz"):
        import voices as _v
        self.voice = voice or "ko-KR-SunHiNeural"
        self.rate = _v.rate_str(_v.parse_rate(rate))
        self.pitch = _v.pitch_str(_v.parse_pitch(pitch))
        self.volume = max(0.05, min(1.0, float(volume)))  # 0~1, 윈도우 전체 볼륨과 따로
        self.on_start = None  # 첫 소리가 나는 순간 불림 (반응 시간 재기용)
        self.cache = data_dir() / "tts_cache"
        self.cache.mkdir(exist_ok=True)
        for old in self.cache.glob("notify_*.wav"):   # 꺼지기 전에 못 지운 알림 소리
            try:
                old.unlink()
            except OSError:
                pass
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.speaking = threading.Event()
        self.current = ""          # 지금 소리 내는 문장 (끼어들기 판단: 스피커 소리와 구분)
        self.hush_until = 0.0      # 말로 멈춘 직후, 남은 말(같은 대답의 나머지)을 하지 않음
        self.timed_out = False
        self.filler_said = False
        self.last_spoke_end = 0.0
        self.synth_timeout = 8.0   # 한 문장 만드는 데 이보다 오래 걸리면 포기
        self.supertonic_engine = None  # 시험용으로 바꿔 끼울 수 있음 (None 이면 실제 엔진)
        # 고른 목소리 대신 다른 목소리로 말하게 되면 이유를 한 번 알려 줌 (on_fallback(말할 글))
        self.on_fallback = None
        self.record_status = False   # 비서 본체만 True (설정 창 '들어보기'는 기록 안 함)
        self.used_voice: str | None = None   # 아직 말한 적 없음
        self.fallback_reason = ""
        self._told: set[str] = set()

    # ------------------------------------------------------------ 합성
    FALLBACK_VOICE = "ko-KR-SunHiNeural"
    FALLBACK_MALE = "ko-KR-InJoonNeural"

    def _fallback_for(self, voice: str) -> str:
        """Supertonic 을 아직 못 쓸 때 대신할 인터넷 목소리: 남성을 골랐으면 남성, 여성이면 여성."""
        if self._is_male(voice):
            return self.FALLBACK_MALE
        return self.FALLBACK_VOICE

    def _note_used(self, voice: str, reason: str = "") -> None:
        """실제로 쓴 목소리를 기록 (설정 창에 보여 줌). 고른 것과 다르면 이유를 한 번만 알림."""
        changed = (voice, reason) != (self.used_voice, self.fallback_reason)
        self.used_voice, self.fallback_reason = voice, reason
        if changed and self.record_status:
            try:
                import json as _json
                from config import data_dir as _dd
                (_dd() / "voice_status.json").write_text(_json.dumps(
                    {"chosen": self.voice, "used": voice, "reason": reason, "at": time.time(),
                     "notify": getattr(self, "_notify_logged", None)},
                    ensure_ascii=False), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        if changed and reason:
            log.warning("고른 목소리(%s) 대신 %s 로 말함: %s", self.voice, voice, reason)
        elif changed:
            log.info("목소리: %s 로 말함 (고른 그대로)", voice)
        if reason and reason not in self._told and self.on_fallback:
            self._told.add(reason)
            import voices as _v
            chosen = _v.name_of(self.voice)
            if reason.startswith("인터넷"):
                head = f"{reason}"
            else:
                head = f"고르신 {chosen} 목소리는 {reason}"
            msg = f"{head} 잠깐 {_v.name_of(voice)} 목소리로 말할게요."
            try:
                self.on_fallback(msg)
            except Exception:  # noqa: BLE001
                log.exception("목소리 안내 실패")

    def _cache_file(self, text: str, voice: str | None = None) -> Path:
        voice = voice or self.voice
        if supertonic_tts.is_voice(voice):  # 높낮이는 Supertonic 에 없음
            key = f"{voice}|{self.rate}|s{supertonic_tts.STEPS}|{text}"
            return self.cache / f"{hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]}.wav"
        # CACHE_VER: 예전 버전이 남긴 짧은 대답 파일("네" 등)이 다른 목소리로 남아 있던 문제 → 전부 새로 만듦
        key = f"{CACHE_VER}|{voice}|{self.rate}|{self.pitch}|{text}"
        h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        return self.cache / f"{h}.mp3"

    @staticmethod
    def _is_mp3(path: Path) -> bool:
        """진짜 mp3 인지 (다른 목소리 엔진의 wav 나 반쯤 만든 파일이면 False → 새로 만듦)."""
        try:
            with open(path, "rb") as f:
                head = f.read(4)
        except OSError:
            return False
        return head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)

    def _synth_supertonic(self, text: str, voice: str) -> Path | None:
        path = self._cache_file(text, voice)
        if path.exists() and path.stat().st_size > 44:
            return path
        if supertonic_tts.synth(text, voice, self.rate, path, engine=self.supertonic_engine):
            self._trim_cache()
            return path
        return None

    def _synth(self, text: str) -> Path | None:
        """mp3/wav 파일을 만듦. None 이면 윈도우 목소리로 읽어야 함 (self._why_local 에 이유)."""
        self._why_local = ""
        if self.voice == "local":   # PC 안 목소리를 골랐으면 인터넷으로 보내지 않음
            return None
        voice = self.voice
        reason = ""
        if supertonic_tts.is_voice(voice):
            got = self._synth_supertonic(text, voice)
            if got:
                self._note_used(voice)
                return got
            reason = ("아직 받는 중이라" if self.supertonic_engine is None and not supertonic_tts.ready()
                      else "만들지 못해서")
            voice = self._fallback_for(voice)   # 아직 안 받았거나 실패: 같은 성별의 인터넷 목소리로
        path = self._cache_file(text, voice)
        if path.exists() and path.stat().st_size > 0:
            if self._is_mp3(path):
                self._note_used(voice, reason)
                return path
            log.info("목소리 파일이 이상해서 새로 만듦: %s", path.name)
            path.unlink(missing_ok=True)
        try:
            import edge_tts

            async def run():
                await edge_tts.Communicate(text, voice, rate=self.rate, pitch=self.pitch).save(str(path))

            # 마이크로소프트 서버가 늦으면 오래 기다리지 않고 PC 목소리로 (대답이 멈춰 있지 않게).
            # 연결이 바로 끊긴 경우(늦은 게 아니라)는 한 번 더 시도해서 고른 목소리를 지킴
            t0 = time.time()
            try:
                asyncio.run(asyncio.wait_for(run(), timeout=self.synth_timeout))
            except asyncio.TimeoutError:
                raise
            except Exception as first:  # noqa: BLE001
                if time.time() - t0 > 3:
                    raise
                log.info("edge-tts 한 번 실패, 다시 시도: %s", first or type(first).__name__)
                path.unlink(missing_ok=True)
                asyncio.run(asyncio.wait_for(run(), timeout=self.synth_timeout))
            if path.exists() and path.stat().st_size > 0:
                self._trim_cache()
                self._note_used(voice, reason)
                return path
        except Exception as e:  # 인터넷 끊김, 너무 늦음 등
            log.warning("edge-tts 실패, 윈도우 음성으로 대신합니다 (%s): %s", voice, e or type(e).__name__)
            try:
                path.unlink(missing_ok=True)   # 반쯤 만든 파일이 다음에 잘린 소리로 나오지 않게
            except OSError:
                pass
        # 인터넷 목소리가 안 되면: PC 안 Supertonic 이 받아져 있으면 그걸로 (윈도우 기본 음성보다 훨씬 자연스러움)
        if not supertonic_tts.is_voice(self.voice) and (self.supertonic_engine is not None or supertonic_tts.ready()):
            alt = self.notify_voice_for()   # 설정의 '비슷한 PC 안 목소리' (없으면 같은 성별 1번)
            got = self._synth_supertonic(text, alt)
            if got:
                self._note_used(alt, "인터넷 목소리 서버가 응답하지 않아서")
                log.info("고른 목소리 대신 PC 목소리로 말함 (%s -> %s): %r", voice, alt, text[:30])
                self._refill_later(text)
                return got
        self._why_local = "인터넷 목소리 서버가 응답하지 않아서"
        return None

    @staticmethod
    def _is_male(voice: str) -> bool:
        if supertonic_tts.is_voice(voice):
            return supertonic_tts.voice_name(voice).startswith("M")
        return any(n in voice for n in ("InJoon", "Hyunsu", "BongJin", "GookMin", "Andrew", "Brian", "Remy",
                                        "Florian", "Giuseppe", "William", "Ryan", "Guy", "Christopher"))

    def _local(self, text: str) -> None:
        """윈도우 목소리로 읽기 + 왜 그런지 기록."""
        if self.voice != "local":
            self._note_used("local", getattr(self, "_why_local", "") or "인터넷 목소리 서버가 응답하지 않아서")
        else:
            self._note_used("local")
        self._sapi(text)

    def _trim_cache(self, keep: int = 300) -> None:
        files = sorted(list(self.cache.glob("*.mp3")) + list(self.cache.glob("*.wav")),
                       key=lambda p: p.stat().st_mtime)
        for p in files[:-keep]:
            try:
                p.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------ 재생
    def _play_mp3(self, path: Path) -> None:
        if not IS_WIN:
            return
        import ctypes
        mci = ctypes.windll.winmm.mciSendStringW
        buf = ctypes.create_unicode_buffer(64)
        alias = f"tts{int(time.time() * 1000) % 100000}"
        mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, None)
        mci(f"setaudio {alias} volume to {int(self.volume * 1000)}", None, 0, None)
        mci(f"play {alias}", None, 0, None)
        if self.on_start:
            try:
                self.on_start()
            except Exception:
                pass
        try:
            while not self._stop.is_set():
                mci(f"status {alias} mode", buf, 64, None)
                if buf.value in ("stopped", ""):
                    break
                time.sleep(0.05)
        finally:
            mci(f"stop {alias}", None, 0, None)
            mci(f"close {alias}", None, 0, None)

    def _sapi(self, text: str) -> None:
        """인터넷 목소리가 안 될 때(또는 PC 안 목소리를 골랐을 때) 윈도우 목소리로 읽기."""
        self._sapi_env(text)

    def _sapi_env(self, text: str) -> None:
        """윈도우에 깔린 한국어 음성으로만 읽음 (인터넷으로 글자를 보내지 않음).
        글자는 명령줄이 아니라 환경 변수로 넘겨서, 남이 보낸 알림 글자가 명령으로 바뀔 일이 없음."""
        if not IS_WIN:
            return
        import os
        env = dict(os.environ, CV_SAY=text[:600])
        ps = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$v=$s.GetInstalledVoices()|?{$_.VoiceInfo.Culture.Name -eq 'ko-KR'}|select -First 1; "
              "if($v){$s.SelectVoice($v.VoiceInfo.Name)}else{[console]::beep(880,180); exit}; "
              f"$s.Volume={int(self.volume * 100)}; $s.Rate=1; $s.Speak($env:CV_SAY)")
        proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], env=env, creationflags=0x08000000)
        while proc.poll() is None:
            if self._stop.is_set():
                proc.kill()
                break
            time.sleep(0.05)

    # ------------------------------------------------------------ 바깥에서 쓰는 것
    def say_local(self, text: str) -> None:
        """알림처럼 남이 쓴 글. 기본은 고른 목소리 그대로 (notify_online), 끄거나 인터넷이 안 되면 PC 안 목소리로."""
        text = (text or "").strip()
        if not text or time.time() < self.hush_until:
            return
        with self._lock:
            self.current = text
            self._stop.clear()
            self.speaking.set()
            try:
                path = self._online_notify(text) if self.notify_online else None
                if path is None:
                    path = self._local_neural(text)
                if path:
                    try:
                        self._play_mp3(path)
                    finally:  # 알림 글자는 남기지 않음 (남이 쓴 글)
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            pass
                else:
                    self._sapi_env(text)
            finally:
                self.speaking.clear()
                self.last_spoke_end = time.time()

    def _local_neural(self, text: str) -> Path | None:
        """알림용: Supertonic 이 준비돼 있으면 PC 안에서 자연스러운 목소리로 (인터넷으로 안 보냄)."""
        if self.supertonic_engine is None and not supertonic_tts.ready():
            return None
        voice = self.notify_voice_for()
        if voice != getattr(self, "_notify_logged", None):
            self._notify_logged = voice
            log.info("알림 읽는 목소리: %s (고른 목소리 %s, 남이 보낸 글은 PC 안에서만 읽음)", voice, self.voice)
            self._note_notify(voice)
        path = self.cache / f"notify_{threading.get_ident()}_{int(time.time() * 1000)}.wav"
        if supertonic_tts.synth(text[:600], voice, self.rate, path, engine=self.supertonic_engine):
            return path   # 캐시에 넣지 않음: 다 읽으면 지움
        return None

    notify_voice = "auto"   # 설정 '알림 목소리': auto = 고른 목소리와 같은 성별의 PC 안 목소리
    notify_online = True    # 설정 '알림도 고른 목소리로' (기본 켬): 알림 글을 마이크로소프트 목소리 서버로 보내 고른 목소리로 읽음

    def _online_notify(self, text: str) -> Path | None:
        """알림을 고른 인터넷 목소리 그대로 (설정에서 켰을 때만). 캐시에 남기지 않고 다 읽으면 지움."""
        if self.voice == "local" or supertonic_tts.is_voice(self.voice):
            return None
        path = self.cache / f"notify_{threading.get_ident()}_{int(time.time() * 1000)}.mp3"
        try:
            import edge_tts

            async def run():
                await edge_tts.Communicate(text[:600], self.voice, rate=self.rate, pitch=self.pitch).save(str(path))

            asyncio.run(asyncio.wait_for(run(), timeout=self.synth_timeout))
            if path.exists() and path.stat().st_size > 0:
                if getattr(self, "_notify_logged", None) != self.voice:
                    self._notify_logged = self.voice
                    log.info("알림 읽는 목소리: %s (고른 목소리 그대로, 설정에서 켬)", self.voice)
                    self._note_notify(self.voice)
                return path
        except Exception as e:  # noqa: BLE001
            log.warning("알림을 고른 목소리로 만들지 못해 PC 안 목소리로 읽어요: %s", e or type(e).__name__)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None

    def notify_voice_for(self) -> str:
        """알림(남이 보낸 글)을 읽을 PC 안 목소리. 고른 목소리가 PC 안 목소리면 그대로,
        아니면 설정에서 고른 알림 목소리, 그것도 없으면 같은 성별 (남성 → M1, 여성 → F1)."""
        if supertonic_tts.is_voice(self.voice):
            return self.voice
        if supertonic_tts.is_voice(self.notify_voice):
            return self.notify_voice
        return supertonic_tts.PREFIX + ("M1" if self._is_male(self.voice) else "F1")

    def _note_notify(self, voice: str) -> None:
        if not self.record_status:
            return
        try:
            import json as _json
            from config import data_dir as _dd
            p = _dd() / "voice_status.json"
            try:
                d = _json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                d = {"chosen": self.voice, "used": self.used_voice or self.voice, "reason": self.fallback_reason}
            d["notify"] = voice
            p.write_text(_json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def say(self, text: str) -> None:
        """말이 끝날 때까지 기다립니다. stop() 으로 중간에 끊을 수 있습니다."""
        text = strip_ai_tags((text or "").strip())  # AI 내부 표시(@ignore 등)는 절대 읽지 않음
        if not text or time.time() < self.hush_until:
            return
        with self._lock:
            self.current = text
            self._stop.clear()
            self.speaking.set()
            try:
                log.info("말하기: %s", text)
                path = self._synth(text)
                if path:
                    self._play_mp3(path)
                else:
                    self._local(text)
            finally:
                self.speaking.clear()
                self.last_spoke_end = time.time()

    def say_stream(self, sentences, on_sentence=None, filler: str | None = None,
                   filler_after: float = 1.6, status: str | None = None, status_after: float = 8.0,
                   give_up_after: float = 35.0, gap_timeout: float = 25.0, on_give_up=None) -> str:
        """문장이 하나씩 들어오는 대로 바로 말합니다 (Claude 대답을 끝까지 기다리지 않음).

        sentences: 문장을 하나씩 내놓는 반복자. 다음 문장은 지금 문장을 말하는 동안 미리 만들어 둡니다.
        filler: 첫 문장이 filler_after 초 안에 안 오면 먼저 할 짧은 말 (예: '잠깐만요').
        status: 그래도 status_after 초까지 안 오면 한 번 더 할 말 (예: '찾는 중이에요').
        give_up_after: 첫 문장을 이만큼 기다려도 안 오면 그만 기다리고 on_give_up() 을 부름.
            이때 self.timed_out 이 True 가 됩니다. 말하던 중 다음 문장이 gap_timeout 초 넘게 안 와도 같음.
        돌려주는 값: 실제로 말한 전체 문장.
        """
        import queue as _q
        if time.time() < self.hush_until:
            return ""
        ready: _q.Queue = _q.Queue()
        DONE = object()
        self.timed_out = False
        self.filler_said = False

        def produce():
            try:
                for sent in sentences:
                    sent = strip_ai_tags((sent or "").strip())
                    if not sent:
                        continue
                    if self._stop.is_set() or self.timed_out:
                        break
                    ready.put((sent, self._synth(sent)))
            except Exception:
                log.exception("문장 받기 실패")
            finally:
                ready.put(DONE)

        def say_now(text: str) -> None:
            self.current = text
            fp = self._synth(text)
            if fp:
                self._play_mp3(fp)
            else:
                self._local(text)

        threading.Thread(target=produce, daemon=True, name="tts-produce").start()
        spoken: list[str] = []
        t0 = time.time()
        with self._lock:
            self._stop.clear()
            self.speaking.set()
            try:
                # 0: 잠시만요 전, 1: 상황 안내 전, 2: 포기 전
                stage = 0 if filler else (1 if status else 2)
                while not self._stop.is_set():
                    if spoken:
                        wait = gap_timeout
                    elif stage == 0:
                        wait = filler_after - (time.time() - t0)
                    elif stage == 1:
                        wait = status_after - (time.time() - t0)
                    else:
                        wait = give_up_after - (time.time() - t0)
                    try:
                        item = ready.get(timeout=max(0.05, wait))
                    except _q.Empty:
                        if not spoken and stage == 0:
                            stage = 1 if status else 2
                            self.filler_said = True
                            say_now(filler)
                            continue
                        if not spoken and stage == 1:
                            stage = 2
                            log.info("대답이 늦어서 상황 안내: %s", status)
                            say_now(status)
                            continue
                        log.warning("대답이 %.0f초 넘게 안 와서 그만 기다림 (말한 문장 %d개)",
                                    time.time() - t0, len(spoken))
                        self.timed_out = True
                        if on_give_up:
                            try:
                                on_give_up()
                            except Exception:
                                log.exception("포기 처리 실패")
                        break
                    if item is DONE:
                        break
                    sent, path = item
                    self.current = sent
                    spoken.append(sent)
                    if on_sentence:
                        on_sentence(" ".join(spoken))
                    log.info("말하기: %s", sent)
                    if path:
                        self._play_mp3(path)
                    else:
                        self._local(sent)
            finally:
                self.speaking.clear()
                self.last_spoke_end = time.time()
        return " ".join(spoken)

    def say_async(self, text: str) -> threading.Thread:
        th = threading.Thread(target=self.say, args=(text,), daemon=True)
        th.start()
        return th

    def stop(self) -> None:
        self._stop.set()

    def interrupt(self, hush: float = 1.5) -> None:
        """말로 멈춤: 지금 말을 끊고, 같은 대답의 남은 말도 잠깐 하지 않음."""
        self.hush_until = time.time() + hush
        self._stop.set()

    def _refill_later(self, text: str) -> None:
        """이번엔 다른 목소리로 말했지만, 다음에 같은 말은 고른 목소리로 나오게 뒤에서 다시 만들어 둠 (짧은 말만)."""
        if len(text) > 40 or getattr(self, "_refilling", None) == text:
            return
        self._refilling = text

        def run():
            time.sleep(3)
            old = self.synth_timeout
            try:
                self.synth_timeout = max(old, 15.0)
                path = self._cache_file(text, self.voice)
                if not (path.exists() and path.stat().st_size > 0):
                    import edge_tts
                    asyncio.run(asyncio.wait_for(
                        edge_tts.Communicate(text, self.voice, rate=self.rate, pitch=self.pitch).save(str(path)),
                        timeout=self.synth_timeout))
            except Exception as e:  # noqa: BLE001
                log.info("고른 목소리로 다시 만들기 실패: %s", e or type(e).__name__)
            finally:
                self.synth_timeout = old
                self._refilling = None
        if not supertonic_tts.is_voice(self.voice) and self.voice != "local":
            threading.Thread(target=run, daemon=True, name="tts-refill").start()

    def warm(self, phrases: list[str]) -> None:
        """자주 쓰는 짧은 대답을 미리 만들어 두면 반응이 빨라집니다."""
        for p in phrases:
            self._synth(p)
