"""업데이트 바꿔 끼우기: 다른 프로그램이 폴더를 잡고 있어도 덮어쓰기로 바꾸고, 못 하면 이유를 남김."""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "app"))


def _launcher(tmp: Path):
    spec = importlib.util.spec_from_file_location("launcher_t", ROOT / "launcher.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    base = tmp / "ClaudeVoice"
    m.PROG, m.BASE = base / "program", base
    m.STAGE, m.READY, m.BACKUP = base / "update_staged", base / "update_ready.json", base / "update_backup"
    m.TRIAL, m.LOG, m.BLOCKED = base / "update_trial.json", base / "update_log.txt", base / "update_blocked.json"
    for folder, ver in ((m.PROG, "1"), (m.STAGE, "2")):
        (folder / "app").mkdir(parents=True)
        (folder / "app" / "main.py").write_text(f"v{ver}", encoding="utf-8")
        (folder / "VERSION").write_text(ver, encoding="utf-8")
        (folder / "requirements.txt").write_text("x", encoding="utf-8")
    m.READY.write_text(json.dumps({"version": "2"}), encoding="utf-8")
    return m


def test_locked_folder_is_overwritten(tmp_path, monkeypatch):
    m = _launcher(tmp_path)
    monkeypatch.setattr(m, "_wait_free", lambda folder, tries=20: False)   # 크롬이 폴더를 잡고 있는 상황
    m.BLOCKED.write_text(json.dumps({"version": "2"}), encoding="utf-8")
    assert m.apply_update("python") is True
    assert (m.PROG / "VERSION").read_text() == "2" and (m.PROG / "app" / "main.py").read_text() == "v2"
    assert (m.BACKUP / "VERSION").read_text() == "1"
    assert not m.READY.exists() and not m.STAGE.exists() and not m.BLOCKED.exists()
    assert "덮어쓰기" in m.LOG.read_text(encoding="utf-8")
    # 새 버전이 바로 죽으면 되돌리기 (폴더가 잡혀 있어도)
    monkeypatch.setattr(m, "_move_set", lambda s, d: (_ for _ in ()).throw(OSError("locked")))
    m.rollback()
    assert (m.PROG / "VERSION").read_text() == "1"


def test_normal_move_still_works(tmp_path):
    m = _launcher(tmp_path)
    assert m.apply_update("python") is True
    assert (m.PROG / "VERSION").read_text() == "2" and (m.BACKUP / "VERSION").read_text() == "1"


def test_failure_leaves_reason_and_old_version(tmp_path, monkeypatch):
    m = _launcher(tmp_path)
    monkeypatch.setattr(m, "_wait_free", lambda folder, tries=20: False)
    real = m._copy_set

    def flaky(src, dst):
        if src == m.STAGE:
            raise OSError("파일 잠김")
        real(src, dst)
    monkeypatch.setattr(m, "_copy_set", flaky)
    assert m.apply_update("python") is False
    assert (m.PROG / "VERSION").read_text() == "1"
    assert json.loads(m.BLOCKED.read_text(encoding="utf-8"))["version"] == "2"


def test_launcher_ships_inside_signed_app():
    assert (ROOT / "app" / "launcher_next.py").read_bytes() == (ROOT / "launcher.py").read_bytes()


def test_main_refreshes_launcher_and_leaves_folder(tmp_path, monkeypatch):
    import logging
    import main
    app = tmp_path / "program" / "app"
    app.mkdir(parents=True)
    (app / "launcher_next.py").write_text("NEW", encoding="utf-8")
    (tmp_path / "program" / "launcher.py").write_text("OLD", encoding="utf-8")
    monkeypatch.setattr(main, "APP_DIR", app)
    main.refresh_launcher(logging.getLogger("t"))
    assert (tmp_path / "program" / "launcher.py").read_text() == "NEW"
    monkeypatch.chdir(app)
    main.leave_program_folder()
    assert Path.cwd().resolve() != app.resolve()


def test_blocked_version(monkeypatch, tmp_path):
    import updater
    monkeypatch.setattr(updater, "BLOCKED_FLAG", tmp_path / "b.json")
    assert updater.blocked_version() is None
    (tmp_path / "b.json").write_text(json.dumps({"version": "2026.12.13.13"}), encoding="utf-8")
    assert updater.blocked_version() == "2026.12.13.13"


def test_launcher_leaves_program_folder_before_update(tmp_path, monkeypatch):
    """바로가기가 program\\app 에서 켜도 시작기는 바깥 폴더로 나간 뒤에 바꿔 끼움."""
    m = _launcher(tmp_path)
    app_dir = m.PROG / "app"
    monkeypatch.chdir(app_dir)
    seen = {}

    def fake_apply(python):
        seen["cwd"] = Path(os.getcwd()).resolve()
        return False

    monkeypatch.setattr(m, "apply_update", fake_apply)
    monkeypatch.setattr(m, "run_once", lambda python, extra: (0, 1.0))
    m.main()
    assert seen["cwd"] == m.BASE.resolve()


def test_shortcuts_start_outside_program_folder():
    src = (ROOT / "app" / "install_tools.py").read_text(encoding="utf-8")
    assert "LNK_DIR=str(APP_DIR.parent.parent)" in src
    ps = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
    assert "-WorkingDirectory $prog" not in ps and '(Join-Path $prog "app")' not in ps


def test_settings_window_scrolls_and_keeps_buttons():
    src = (ROOT / "app" / "settings_gui.py").read_text(encoding="utf-8")
    assert 'bar.pack(side="bottom"' in src and src.index('bar.pack(side="bottom"') < src.index("self.nb = SideNav(")
    assert "t = ttk.Frame(nb)" not in src and src.count("self._page(nb,") == 7
    assert "ttk.Checkbutton(" not in src   # 모두 켜기/끄기 스위치로
    assert "bind_all(ev, self._on_wheel" in src


def test_launcher_break_away_only_on_windows(tmp_path):
    m = _launcher(tmp_path)
    assert m.break_away("python") is False
    assert m._in_job() is False
