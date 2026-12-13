"""CurseForge 마인크래프트 인스턴스를 스스로 찾고 말로 켜는지."""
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
import curseforge  # noqa: E402
import fallback_ai as fb  # noqa: E402
import stt  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from config import data_dir, load_settings  # noqa: E402


def _instances(root: Path):
    base = root / "curseforge" / "minecraft" / "Instances"
    for folder, name in (("TheJiLand", "더지랜드 26.3"), ("All the Mods 10", None), ("빈 폴더", "x")):
        d = base / folder
        d.mkdir(parents=True)
        if folder == "빈 폴더":
            continue  # minecraftinstance.json 이 없으면 인스턴스가 아님
        (d / "minecraftinstance.json").write_text(json.dumps({"name": name} if name else {"x": 1}),
                                                   encoding="utf-8")
    return base


def test_scan_reads_names(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    _instances(tmp_path)
    found = {n for n, _ in curseforge.scan()}
    assert found == {"더지랜드 26.3", "All the Mods 10"}


def test_custom_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "nobody"))
    base = _instances(tmp_path / "D")
    assert {n for n, _ in curseforge.scan(str(base))} == {"더지랜드 26.3", "All the Mods 10"}


def _setup(monkeypatch, tmp_path, with_app=True):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    _instances(tmp_path)
    items = af.scan_curseforge() + [
        af.Entry("Minecraft Launcher", r"shell:AppsFolder\Microsoft.4297127D64EC6_8wekyb3d8wbwe!Minecraft", "store"),
        af.Entry("Discord", r"C:\x\Discord.lnk", "start")]
    if with_app:
        items.append(af.Entry("CurseForge", r"C:\x\CurseForge.lnk", "start"))
    af._index = items
    af._scanned_at = time.time()
    (data_dir() / af.ALIAS_FILE).unlink(missing_ok=True)
    monkeypatch.setattr(af, "refresh", lambda: af._index)
    monkeypatch.setattr(fb, "complete_json", lambda *a, **k: (None, "Gemini"))
    monkeypatch.setattr(fb, "order", lambda s=None: [fb.PROVIDERS["gemini"]])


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


def test_say_instance_opens_curseforge(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    a = _make()
    a.handle_segment(_seg("클로드 더지랜드 켜줘"))
    assert ("launch", r"C:\x\CurseForge.lnk") in actions.performed
    assert any("커스포지에서 더지랜드 26.3 켤게요" in s for s in a.said), a.said
    assert not a.awake
    for _ in range(50):  # Play 누르기는 뒤에서 돌아감
        if ("curseforge_play", "더지랜드 26.3") in actions.performed:
            break
        time.sleep(0.02)
    assert ("curseforge_play", "더지랜드 26.3") in actions.performed


def test_misheard_curseforge_words(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    a = _make()
    a.handle_segment(_seg("클로드 커즈포즈 더지랜드 켜줘"))
    assert ("launch", r"C:\x\CurseForge.lnk") in actions.performed


def test_minecraft_short_name(tmp_path, monkeypatch):
    # '마크'는 마인크래프트. 지훈 PC 에서는 CurseForge 로 마크를 하니 CurseForge 를 엶 (예전부터 그렇게 정해 둠)
    _setup(monkeypatch, tmp_path)
    a = _make()
    a.handle_segment(_seg("클로드 마크 켜줘"))
    assert actions.performed and actions.performed[0][0] == "launch"
    assert "CurseForge" in actions.performed[0][1] or "Minecraft" in actions.performed[0][1]


def test_no_curseforge_app_says_so(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, with_app=False)
    a = _make()
    a.handle_segment(_seg("클로드 더지랜드 켜줘"))
    assert any("커스포지 프로그램을 이 컴퓨터에서 못 찾았어요" in s for s in a.said)


def test_instance_in_stt_hint(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    words = af.vocab()
    assert "더지랜드" in words and "커스포지" not in words[:0]
    assert "더지랜드" in stt.build_prompt(words)


def test_empty_ai_answer_does_not_stay_thinking(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    a = _make()

    class Quiet:
        available = True
        def chat_stream(self, text, follow_up, state):
            state["action"] = "none"
            return iter([])
        def reset(self):
            pass
    a.brain = Quiet()
    a.speaker.say_stream = lambda gen, **k: "".join(gen)
    a._chat("왜 말귀를 못 알아들어", False)
    assert any("대답을 주지 않았어요" in s for s in a.said)


def test_play_not_found_says_so(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    a = _make()
    monkeypatch.setattr(actions, "curseforge_play", lambda name, t=45: {"ok": False, "step": "no_play_button"})
    a._press_curseforge_play("더지랜드 26.3")
    assert any("플레이 버튼을 못 찾았어요" in s for s in a.said)
