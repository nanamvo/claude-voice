"""설정 파일 읽기/쓰기.

설정과 배운 명령, 알림은 %APPDATA%\\ClaudeVoice 에 저장합니다
(윈도우 계정 폴더라서 프로그램을 다시 깔아도 남습니다).
"""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
DEFAULT_SETTINGS_FILE = ROOT_DIR / "config" / "settings.default.json"


def data_dir() -> Path:
    base = os.environ.get("CLAUDE_VOICE_DATA")
    if base:
        p = Path(base)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA", Path.home())) / "ClaudeVoice"
    else:
        p = Path.home() / ".claude_voice"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    base = os.environ.get("CLAUDE_VOICE_MODELS")
    if base:
        p = Path(base)
    elif sys.platform == "win32":
        p = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ClaudeVoice" / "models"
    else:
        p = Path.home() / ".claude_voice" / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


SETTINGS_FILE = None  # 지연 계산
_lock = threading.RLock()


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_defaults() -> dict:
    with open(DEFAULT_SETTINGS_FILE, encoding="utf-8") as f:
        return json.load(f)


def load_settings() -> dict:
    """기본값 위에 사용자 설정을 덮어서 돌려줍니다."""
    with _lock:
        settings = load_defaults()
        path = settings_path()
        if path.exists():
            try:
                with open(path, encoding="utf-8") as f:
                    user = json.load(f)
                # 예전 기본값(0.45)이 그대로 저장돼 있으면 새 기본값으로 (말 끊김 고침)
                if user.get("end_silence_sec") == 0.45:
                    user.pop("end_silence_sec")
                settings.update(user)
            except (OSError, json.JSONDecodeError):
                pass
        # 환경 변수의 API 키도 허용
        if not settings.get("anthropic_api_key"):
            settings["anthropic_api_key"] = os.environ.get("ANTHROPIC_API_KEY", "")
        # 어제 깔았던 hey-claude 의 .env 키를 그대로 이어서 씀 (다시 넣지 않아도 되게)
        if not settings.get("anthropic_api_key"):
            hc = find_hey_claude()
            if hc:
                settings["anthropic_api_key"] = _env_value(hc / ".env", "ANTHROPIC_API_KEY")
        return settings


def hey_claude_candidates() -> list[Path]:
    home = Path.home()
    names = ("hey-claude", "hey_claude", "heyclaude")
    bases = [home, home / "Desktop", home / "바탕 화면", home / "Downloads", home / "Documents",
             home / "OneDrive" / "Desktop", home / "OneDrive" / "바탕 화면", Path("C:/")]
    out = []
    if os.environ.get("HEY_CLAUDE_DIR"):
        out.append(Path(os.environ["HEY_CLAUDE_DIR"]))
    for b in bases:
        for n in names:
            out.append(b / n)
            out.append(b / n / n)  # 압축을 풀면 폴더가 한 번 더 생기는 경우
    return out


def find_hey_claude() -> Path | None:
    """어제 설치한 hey-claude 폴더 (.env 가 있는 곳)."""
    for c in hey_claude_candidates():
        try:
            if (c / ".env").is_file():
                return c
        except OSError:
            continue
    return None


def _env_value(path: Path, key: str) -> str:
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith(key) and "=" in line:
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def save_settings(settings: dict) -> None:
    with _lock:
        path = settings_path()
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def load_json(name: str, default):
    path = data_dir() / name
    if not path.exists():
        return copy.deepcopy(default)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return copy.deepcopy(default)


def save_json(name: str, data) -> None:
    with _lock:
        path = data_dir() / name
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
