"""설치 도우미 (install.bat 이 부름).

python install_tools.py models      음성 모델 받기
python install_tools.py autostart on|off
python install_tools.py shortcuts   바탕화면/시작 메뉴 바로가기
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import APP_DIR, load_settings, models_dir  # noqa: E402

VOSK_NAME = "vosk-model-small-ko-0.22"
VOSK_URL = f"https://alphacephei.com/vosk/models/{VOSK_NAME}.zip"


def _progress(block, size, total):
    if total > 0:
        pct = min(100, block * size * 100 // total)
        print(f"\r  받는 중... {pct}%", end="", flush=True)


def download_models() -> None:
    dest = models_dir()
    target = dest / VOSK_NAME
    if not target.exists():
        print("[1/2] 호출어용 한국어 음성인식 모델(약 82MB)을 받습니다.")
        zip_path = dest / f"{VOSK_NAME}.zip"
        urllib.request.urlretrieve(VOSK_URL, zip_path, _progress)
        print()
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(dest)
        zip_path.unlink(missing_ok=True)
    else:
        print("[1/2] 호출어 모델은 이미 있어요.")
    settings = load_settings()
    if settings.get("stt_engine", "whisper") == "whisper":
        size = settings.get("whisper_model", "small")
        print(f"[2/2] 받아쓰기 모델(Whisper {size}, small 기준 약 460MB)을 받습니다. 몇 분 걸릴 수 있어요.")
        from faster_whisper import WhisperModel
        from stt import model_id
        WhisperModel(model_id(size), device="cpu", compute_type="int8", download_root=str(dest / "whisper"))
    print("모델 준비 완료.")


def _shell_folder(name: str) -> Path:
    ps = f"[Environment]::GetFolderPath('{name}')"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    return Path(out.stdout.strip())


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def make_shortcut(lnk: Path, target: str, args: str, icon: str | None = None, desc: str = "") -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK_PATH);"
        "$s.TargetPath=$env:LNK_TARGET;$s.Arguments=$env:LNK_ARGS;$s.WorkingDirectory=$env:LNK_DIR;"
        "$s.Description=$env:LNK_DESC;"
        "if($env:LNK_ICON){$s.IconLocation=$env:LNK_ICON};$s.Save()"
    )
    env = dict(os.environ, LNK_PATH=str(lnk), LNK_TARGET=target, LNK_ARGS=args, LNK_DIR=str(APP_DIR.parent.parent),
               LNK_DESC=desc, LNK_ICON=icon or "")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], env=env, check=True)


def _icon() -> str | None:
    choice = str(load_settings().get("app_icon", "빛실"))
    ico = APP_DIR.parent / "config" / "icons" / f"아이콘{choice}.ico"
    if not ico.exists():
        ico = APP_DIR.parent / "config" / "claude_voice.ico"
    if not ico.exists():
        try:
            from main import tray_icon_image
            tray_icon_image().save(ico, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
        except Exception:
            return None
    return str(ico)


def startup_lnk() -> Path:
    return _shell_folder("Startup") / "클로드 음성비서.lnk"


def set_autostart(enable: bool) -> None:
    lnk = startup_lnk()
    if enable:
        make_shortcut(lnk, _pythonw(), f'"{APP_DIR.parent / "launcher.py"}"', _icon(), "클로드 음성비서 (자동 실행)")
        print("윈도우 시작 시 자동 실행: 켬")
    else:
        lnk.unlink(missing_ok=True)
        print("윈도우 시작 시 자동 실행: 끔")


def autostart_enabled() -> bool:
    try:
        return startup_lnk().exists()
    except Exception:
        return False


def make_shortcuts() -> None:
    desk = _shell_folder("Desktop")
    programs = _shell_folder("Programs") / "클로드 음성비서"
    icon = _icon()
    for folder in (desk, programs):
        make_shortcut(folder / "클로드 음성비서.lnk", _pythonw(), f'"{APP_DIR.parent / "launcher.py"}"', icon, "클로드 음성비서 켜기")
        make_shortcut(folder / "클로드 비서 설정.lnk", _pythonw(), f'"{APP_DIR / "settings_gui.py"}"', icon,
                      "클로드 음성비서 설정")
    print("바탕화면과 시작 메뉴에 바로가기를 만들었어요.")


ICON_VERSION = "빛실-1"   # 아이콘을 바꿀 때마다 올리면, 다음 실행 때 바로가기 아이콘을 한 번 새로 고침


def _taskbar_pins() -> list[Path]:
    """작업표시줄에 고정된 바로가기 중 이 비서(launcher.py·settings_gui.py)를 여는 것."""
    root = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar"
    if not root.is_dir():
        return []
    ps = ("$w=New-Object -ComObject WScript.Shell;Get-ChildItem -LiteralPath $env:PIN_DIR -Filter *.lnk | ForEach-Object {"
          "$s=$w.CreateShortcut($_.FullName); if(($s.Arguments -like '*launcher.py*') -or ($s.Arguments -like '*settings_gui.py*'))"
          "{ $_.FullName } }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                         env=dict(os.environ, PIN_DIR=str(root)), timeout=60)
    return [Path(x) for x in out.stdout.splitlines() if x.strip()]


def _set_lnk_icon(lnk: Path, icon: str) -> None:
    ps = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK_PATH);$s.IconLocation=$env:LNK_ICON;$s.Save()"
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=dict(os.environ, LNK_PATH=str(lnk), LNK_ICON=icon),
                   check=True, timeout=60)


def _refresh_icon_cache() -> None:
    """윈도우에게 아이콘이 바뀌었다고 알림 (탐색기를 끄지 않는 순한 방법 두 가지)."""
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)   # SHCNE_ASSOCCHANGED
    except Exception:  # noqa: BLE001
        pass
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "ie4uinit.exe"
    if exe.exists():
        subprocess.run([str(exe), "-show"], capture_output=True, timeout=30)


def refresh_icons_if_needed() -> bool:
    """업데이트로 아이콘이 바뀌었으면 한 번만: 설정값을 새 아이콘으로, 바로가기·자동 실행·작업표시줄 고정 아이콘을
    새 그림으로 바꾸고 아이콘 캐시를 새로 고침. 바뀐 게 있으면 True."""
    from config import save_settings
    s = load_settings()
    if s.get("icon_applied") == ICON_VERSION:
        return False
    s["app_icon"] = "빛실"
    save_settings(s)
    if sys.platform == "win32":
        icon = _icon()
        if icon:
            for folder in (_shell_folder("Desktop"), _shell_folder("Programs") / "클로드 음성비서"):
                for n in ("클로드 음성비서.lnk", "클로드 비서 설정.lnk"):
                    lnk = folder / n
                    if lnk.exists():
                        _set_lnk_icon(lnk, icon)
            if autostart_enabled():
                _set_lnk_icon(startup_lnk(), icon)
            for lnk in _taskbar_pins():
                _set_lnk_icon(lnk, icon)
            _refresh_icon_cache()
    s = load_settings()
    s["icon_applied"] = ICON_VERSION
    save_settings(s)
    return True


def remove_all() -> None:
    set_autostart(False)
    for folder in (_shell_folder("Desktop"),):
        for n in ("클로드 음성비서.lnk", "클로드 비서 설정.lnk"):
            (folder / n).unlink(missing_ok=True)
    shutil.rmtree(_shell_folder("Programs") / "클로드 음성비서", ignore_errors=True)
    print("바로가기와 자동 실행을 지웠어요.")


def setup_webcam() -> None:
    """웹캠 손동작: 손동작 모델 파일(약 8MB, 구글 MediaPipe)을 받고 설정에서 켭니다."""
    from config import save_settings
    from vision import MODEL_URL
    dest = models_dir() / "vision"
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / "gesture_recognizer.task"
    if not target.exists():
        print("손동작 모델을 받습니다.")
        urllib.request.urlretrieve(MODEL_URL, target, _progress)
        print()
    s = load_settings()
    s["webcam_gestures"] = True
    save_settings(s)
    print("웹캠 손동작을 켰어요. 비서를 다시 시작하면 적용돼요.")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "models":
        download_models()
    elif cmd == "autostart":
        set_autostart(len(sys.argv) < 3 or sys.argv[2] != "off")
    elif cmd == "shortcuts":
        make_shortcuts()
    elif cmd == "webcam":
        setup_webcam()
    elif cmd == "remove":
        remove_all()
    else:
        print(__doc__)
