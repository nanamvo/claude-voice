"""알림 읽어 주기 (카톡 읽음 표시 안 건드림), 게임 중 방해 금지."""
import ast
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

import notify  # noqa: E402
import quiet  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402

TOAST = ('<toast><visual><binding template="ToastGeneric"><text>민수</text>'
         '<text>오늘 저녁 7시 어때?</text></binding></visual></toast>')


# ---------------------------------------------------------------- 알아듣기
def test_parse_notify():
    for t in ("방금 뭐 왔어", "카톡 읽어 줘", "카톡 온 거 있어", "누가 카톡 보냈어", "디스코드 뭐 왔어", "메일 왔어?"):
        assert parse(t).kind == "notify_read", t
    assert parse("카톡 읽어 줘").params["app"] == "카카오톡"
    assert parse("카톡 읽어 주지 마").kind == "notify_toggle"
    assert parse("카톡 읽어 주지 마").params["on"] is False
    assert parse("알림 읽어 주기 켜 줘").params["on"] is True
    # 원래 명령은 그대로
    assert parse("알림 뭐 있어").kind == "reminder_list"
    assert parse("알림 취소해 줘").kind == "reminder_cancel"
    assert parse("민수한테 카톡으로 늦는다고 보내줘").kind == "kakao"
    assert parse("카톡 열어 줘").kind == "open_app"
    assert parse("택배 왔어?").kind == "chat"
    assert parse("어제 누가 왔어").kind != "notify_read"


# ---------------------------------------------------------------- 윈도우 알림 기록
def test_parse_toast():
    assert notify.parse_toast(TOAST) == ("민수", "오늘 저녁 7시 어때?")
    assert notify.parse_toast(b"not xml")[0] == ""


def _make_db(path):
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE NotificationHandler (RecordId INTEGER, PrimaryId TEXT)')
    db.execute('CREATE TABLE Notification ("Order" INTEGER, Id INTEGER, Type TEXT, Payload BLOB, '
               'HandlerId INTEGER, ArrivalTime INTEGER)')
    db.execute("INSERT INTO NotificationHandler VALUES (1, 'KakaoTalk')")
    db.execute("INSERT INTO NotificationHandler VALUES (2, 'Discord')")
    db.execute("INSERT INTO Notification VALUES (1, 1, 'toast', ?, 1, 0)", (TOAST.encode(),))
    db.commit()
    return db


def test_toast_db_reads_only_new(tmp_path):
    path = str(tmp_path / "wpndatabase.db")
    db = _make_db(path)
    t = notify.ToastDB(path)
    assert t.poll() == []                    # 처음엔 기준만 잡음 (예전 알림을 몰아서 읽지 않음)
    db.execute("INSERT INTO Notification VALUES (2, 2, 'toast', ?, 2, 0)",
               ('<toast><visual><binding><text>서버</text><text>새 공지</text></binding></visual></toast>',))
    db.commit()
    time.sleep(0.05)
    os.utime(path)
    got = t.poll()
    assert [(n.app, n.title, n.body) for n in got] == [("디스코드", "서버", "새 공지")]
    assert t.poll() == []
    t.close()
    db.close()


def test_kakao_note_and_no_preview():
    n = notify.kakao_note(["카카오톡", "민 수", "오늘 저녁 7시 어때?"])
    assert n and n.app == "카카오톡" and n.body
    n = notify.kakao_note(["민수", "새로운 메시지가 도착했습니다."])
    assert n and n.no_preview and n.line() == "카카오톡 알림이 왔어요."


def test_wanted_and_dedup():
    s = {"notify_apps": "카카오톡"}
    assert notify.wanted(s, "카카오톡") and not notify.wanted(s, "디스코드")
    assert notify.wanted({"notify_apps": ""}, "디스코드")

    class Src:
        def __init__(self):
            self.items = []

        def poll(self):
            out, self.items = self.items, []
            return out

        def close(self):
            pass
    a, b = Src(), Src()
    w = notify.Watcher({}, lambda n: None, sources=[a, b])
    a.items = [notify.Note("카카오톡", "민수", "안녕")]
    b.items = [notify.Note("카카오톡", "민수", "안녕", source="popup")]
    assert len(w.poll_once()) == 1           # 윈도우 알림과 카톡 팝업에 같은 게 떠도 한 번만


def test_notify_never_touches_kakao_window():
    """읽음 표시가 사라지지 않게: 카톡 창을 앞으로 가져오거나, 누르거나, 창에 메시지를 보내는 코드가 없어야 함."""
    src = (APP / "notify.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            called.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
    banned = {"SetForegroundWindow", "PostMessageW", "PostMessage", "SendMessageW", "SendMessage",
              "SendInput", "keybd_event", "mouse_event", "PrintWindow", "GetWindowTextW", "GetWindowText",
              "ShowWindow", "BringWindowToTop", "SetActiveWindow", "click", "press", "hotkey", "startfile"}
    assert not (called & banned), called & banned
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    for mod in ("actions", "kakao", "screen_control", "pyautogui", "pywinauto"):
        assert mod not in imported, mod


# ---------------------------------------------------------------- 게임 중 방해 금지
def test_game_mode(monkeypatch):
    state = {"st": quiet.QUNS_ACCEPTS if hasattr(quiet, "QUNS_ACCEPTS") else 5, "fg": (False, "")}
    monkeypatch.setattr(quiet, "_notification_state", lambda: state["st"])
    monkeypatch.setattr(quiet, "_foreground_full", lambda: state["fg"])
    g = quiet.GameMode({"game_quiet": True})
    g.settle_sec = 0
    assert not g.on()
    state["fg"] = (False, r"C:\Program Files (x86)\Steam\steamapps\common\Game\game.exe")
    g._cache = (0, False, "")
    assert g.on()                            # 게임 폴더의 창 모드 게임도
    assert g.ended() is None
    g.hold(); g.hold()
    state["fg"] = (True, r"C:\Program Files\Google\Chrome\chrome.exe")
    g._cache = (0, False, "")
    assert g.ended() is None                 # 잠깐 나온 건 아직 끝난 게 아님
    assert g.ended() == 2 and g.ended() is None
    assert not quiet.looks_like_game(r"C:\Program Files (x86)\Steam\steam.exe")
    g2 = quiet.GameMode({"game_quiet": False})
    state["st"] = quiet.QUNS_D3D
    assert not g2.on()


# ---------------------------------------------------------------- 비서에 연결
def _assistant():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said, a.shown = [], []
    a.speaker.say = lambda t: a.said.append(t)
    a.speaker.say_local = lambda t: a.said.append(t)
    a.ui.show = lambda state, user_text="", reply="": a.shown.append((state, reply))
    return a


def test_note_spoken_when_idle_and_held_during_game(monkeypatch):
    a = _assistant()
    game = {"on": False}
    monkeypatch.setattr(a.game, "on", lambda: game["on"])
    n = notify.Note("카카오톡", "민수", "오늘 저녁 7시 어때?")
    a.notes.recent.append(n)
    a._on_note(n)
    assert a.said[-1] == "카카오톡, 민수: 오늘 저녁 7시 어때?"
    game["on"] = True
    a.said.clear(); a.shown.clear()
    a._on_note(notify.Note("디스코드", "서버", "공지"))
    a._on_note(notify.Note("디스코드", "서버", "공지 2"))
    assert a.said == [] and a.shown == [] and a.game.held == 2
    # 게임 중에도 부르면 대답 (알림 다시 읽기)
    a.handle_text("방금 뭐 왔어", follow_up=False)
    assert "민수" in a.said[-1]
    a.said.clear()
    a.awake_until = 0
    a.pending = None
    a.game.was_on = True
    a.game.settle_sec = 0
    game["on"] = False
    a._notes_tick()
    a._notes_tick()
    assert a.said == ["게임하는 동안 알림 2개 왔어요. 들으시려면 '방금 뭐 왔어'라고 해 주세요."]


def test_note_waits_while_talking():
    a = _assistant()
    a.game.on = lambda: False
    a.awake_until = time.time() + 30
    a._on_note(notify.Note("카카오톡", "민수", "안녕"))
    assert a.said == [] and a._note_q


def test_reminder_during_game_is_voice_only():
    a = _assistant()
    a.game.on = lambda: True
    a._on_reminder({"kind": "reminder", "label": "약 먹기"})
    assert a.said and a.shown == []


def test_notify_read_and_toggle():
    a = _assistant()
    a.game.on = lambda: False
    a.handle_text("카톡 읽어 줘", follow_up=False)
    assert "알림이 없어요" in a.said[-1]
    a.notes.recent.append(notify.Note("카카오톡", "민수", "안녕"))
    a.notes.recent.append(notify.Note("디스코드", "서버", "공지"))
    a.handle_text("카톡 읽어 줘", follow_up=False)
    assert "민수" in a.said[-1] and "서버" not in a.said[-1]
    a.handle_text("방금 뭐 왔어", follow_up=False)
    assert "2개" in a.said[-1]
    a.handle_text("카톡 읽어 주지 마", follow_up=False)
    assert a.settings["notify_enabled"] is False
    a.handle_text("알림 읽어 주기 켜 줘", follow_up=False)
    assert a.settings["notify_enabled"] is True
