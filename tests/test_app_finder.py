"""설정 없이 설치된 프로그램·게임을 스스로 찾는지."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import app_finder as af  # noqa: E402
import fallback_ai as fb  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from config import data_dir, load_settings  # noqa: E402

GAMES = [af.Entry("Yu-Gi-Oh! Master Duel", "steam://rungameid/1449850", "steam"),
         af.Entry("ELDEN RING NIGHTREIGN", "steam://rungameid/2622380", "steam"),
         af.Entry("Battle.net", r"C:\x\Battle.net.lnk", "start"),
         af.Entry("Discord", r"C:\x\Discord.lnk", "start"),
         af.Entry("Minecraft Launcher", r"shell:AppsFolder\Microsoft.4297127D64EC6_8wekyb3d8wbwe!Minecraft", "store")]


def _setup(monkeypatch, ai=None):
    af._index = list(GAMES)
    af._scanned_at = time.time()
    (data_dir() / af.ALIAS_FILE).unlink(missing_ok=True)
    monkeypatch.setattr(af, "refresh", lambda: af._index)
    calls = []

    def fake_json(settings, system, user, max_tokens=800):
        calls.append(user)
        return (ai(user) if ai else None), "Gemini"
    monkeypatch.setattr(fb, "complete_json", fake_json)
    monkeypatch.setattr(fb, "order", lambda s=None: [fb.PROVIDERS["gemini"]])
    return calls


def _make():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    actions.performed.clear()
    return a


def _seg(t):
    return Segment(t, b"", time.time(), time.time())


def _pick(name):
    def ai(user):
        for line in user.splitlines():
            if line.endswith(". " + name):
                return {"index": int(line.split(".")[0]), "sure": True}
        return {"index": None, "sure": False}
    return ai


def test_scan_steam_and_epic(tmp_path, monkeypatch):
    root = tmp_path / "Steam"
    lib2 = tmp_path / "Games"
    (root / "steamapps").mkdir(parents=True)
    (lib2 / "steamapps").mkdir(parents=True)
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n "0"\n {\n  "path" "%s"\n }\n "1"\n {\n  "path" "%s"\n }\n}\n'
        % (str(root).replace("\\", "\\\\"), str(lib2).replace("\\", "\\\\")))
    (lib2 / "steamapps" / "appmanifest_1449850.acf").write_text(
        '"AppState"\n{\n "appid" "1449850"\n "name" "Yu-Gi-Oh!  Master Duel"\n}\n')
    (root / "steamapps" / "appmanifest_228980.acf").write_text(
        '"AppState"\n{\n "appid" "228980"\n "name" "Steamworks Common Redistributables"\n}\n')
    got = af.scan_steam(root)
    assert [(e.name, e.target) for e in got] == [("Yu-Gi-Oh!  Master Duel", "steam://rungameid/1449850")]

    man = tmp_path / "pd" / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    man.mkdir(parents=True)
    (man / "a.item").write_text(json.dumps({"DisplayName": "Fortnite", "AppName": "Fortnite",
                                            "CatalogNamespace": "fn", "CatalogItemId": "4fe"}))
    monkeypatch.setenv("ProgramData", str(tmp_path / "pd"))
    ep = af.scan_epic()
    assert ep[0].target == "com.epicgames.launcher://apps/fn:4fe:Fortnite?action=launch&silent=true"


def test_misheard_game_name_launches_and_is_remembered(monkeypatch):
    calls = _setup(monkeypatch, _pick("Yu-Gi-Oh! Master Duel"))
    a = _make()
    a.handle_segment(_seg("클로드 유희왕 마스터드 틀어줘"))
    assert ("launch", "steam://rungameid/1449850") in actions.performed
    assert any("유희왕 마스터 듀얼 켤게요" in s for s in a.said)  # 영어 이름 대신 한글 이름으로 말함
    assert len(calls) <= 1   # 한글 이름표로 바로 맞추면 AI 도 안 부름
    assert not a.awake       # 게임을 켜면 이어듣기를 닫음 (게임 소리를 AI 에 안 보냄)
    # 두 번째부터는 AI 없이 바로
    calls.clear()
    actions.performed.clear()
    a.handle_segment(_seg("클로드 유희왕 마스터드 틀어줘"))
    assert ("launch", "steam://rungameid/1449850") in actions.performed
    assert len(calls) == 0   # 기억해 둔 이름이라 AI 를 부르지 않음


def test_unsure_asks_then_remembers(monkeypatch):
    _setup(monkeypatch, lambda u: None)  # AI 가 대답 못 함
    a = _make()
    a.handle_segment(_seg("클로드 엘든 링 켜줘"))
    a.handle_segment(_seg("엘든링 켜 줘"))
    if not any("launch" == p[0] for p in actions.performed):
        assert a.said[-1].endswith("말씀이세요?")
        a.handle_segment(_seg("응"))
    assert ("launch", "steam://rungameid/2622380") in actions.performed


def test_not_installed_offers_steam_store(monkeypatch):
    _setup(monkeypatch, lambda u: {"index": None, "sure": False})
    a = _make()
    a.handle_segment(_seg("클로드 하데스 투 켜줘"))
    assert "스팀 상점에서 찾아볼까요" in a.said[-1]
    a.handle_segment(_seg("응"))
    assert actions.performed[-1][0] == "open_url"
    assert actions.performed[-1][1].startswith("https://store.steampowered.com/search/?term=")


def test_game_choose_uses_found_games(monkeypatch):
    _setup(monkeypatch)
    a = _make()
    a.settings["apps"] = []
    a.handle_segment(_seg("클로드 게임 켜줘"))
    assert "Master Duel" in a.said[-1]


def test_sound_match():
    assert af.local_score("디스코드", GAMES[3]) >= 0.92
    assert af.rank("마인크래프트", GAMES, 1)[0][1].name == "Minecraft Launcher"
    assert af.rank("유희왕 마스터 듀얼", GAMES, 1)[0][1].name == "Yu-Gi-Oh! Master Duel"


def test_misrecognized_master_duel_still_launches(monkeypatch):
    """'유희왕 마스터 듀얼 열어줘'가 '유형 마스터 D 열어줘'로 받아써져도 묻지 않고 켬."""
    _setup(monkeypatch, lambda user: {"index": None, "sure": False})
    a = _make()
    a.handle_segment(_seg("클로드 유형 마스터 D 열어줘"))
    assert ("launch", "steam://rungameid/1449850") in actions.performed
    assert not any("말씀이세요" in s for s in a.said)


def test_play_title_not_an_app_plays_video(monkeypatch):
    """실제로 틀린 말: '님도 하셈 부거 나옴 틀어줘' — 프로그램이 아니라 영상 제목. 스팀 상점 말고 영상을 틂."""
    _setup(monkeypatch, lambda u: {"index": None, "sure": False})
    a = _make()
    a._ai_route = lambda *x, **k: False
    a.handle_segment(_seg("클로드 님도 하셈 부거 나옴 틀어줘"))
    assert not any("스팀 상점" in s for s in a.said)
    assert any(p[0].startswith("youtube") or "youtube" in str(p) for p in actions.performed), actions.performed


def test_play_word_still_launches_installed_game(monkeypatch):
    """'유희왕 마스터 듀얼 틀어줘'처럼 깔린 게임이면 그대로 켬."""
    _setup(monkeypatch)
    a = _make()
    a.handle_segment(_seg("클로드 유희왕 마스터 듀얼 틀어줘"))
    assert ("launch", "steam://rungameid/1449850") in actions.performed
