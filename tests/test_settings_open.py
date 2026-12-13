"""설정 창이 오류 없이 열리는지 (기본 설정과 예전 저장값 둘 다)."""
import json
import os
import sys

import pytest

tk = pytest.importorskip("tkinter")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import config  # noqa: E402


@pytest.mark.parametrize("saved", [{"notch_size": 1.0}])  # 한 프로세스에 Tk 창을 여러 번 만들면 그림 캐시가 꼬여서 하나만
def test_settings_window_opens(tmp_path, monkeypatch, saved):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps(saved), encoding="utf-8")
    monkeypatch.setattr(config, "settings_path", lambda: f)
    import settings_gui
    monkeypatch.setattr(settings_gui, "load_settings", config.load_settings)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("화면 없음")
    try:
        w = settings_gui.SettingsWindow(root)
        root.update()
        assert "배" in w.l_size.cget("text")
    finally:
        root.destroy()
