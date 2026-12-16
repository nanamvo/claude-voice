"""클로드 음성비서 시작기.

바로가기와 자동 시작은 이 파일을 켭니다. 하는 일
1. app/main.py 를 켜고 지켜봄
2. 받아 둔 새 버전이 있으면 프로그램이 쉬는 동안 바꿔 넣음 (이전 버전은 backup 폴더에 보관)
3. 새 버전이 1분 안에 죽거나, 스스로 점검(health.json)에서 꼭 필요한 것(노치·비서 일꾼)이 실패하면 이전 버전으로 되돌림
이 파일은 새 버전의 app/launcher_next.py 로 비서가 켜질 때 바꿔 둡니다.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROG = Path(__file__).resolve().parent
BASE = PROG.parent
STAGE = BASE / "update_staged"
READY = BASE / "update_ready.json"
BACKUP = BASE / "update_backup"
TRIAL = BASE / "update_trial.json"
LOG = BASE / "update_log.txt"
BLOCKED = BASE / "update_blocked.json"   # 바꿔 끼우지 못했을 때 이유 (설정 창·비서가 읽음)
SWAP = ("app", "config", "installer", "VERSION", "requirements.txt", "README_사용안내.md")
EXIT_UPDATE, EXIT_RESTART = 3, 4
TRIAL_SEC = 60
HEALTH_WAIT = 90                          # 1분 시험이 끝나고도 점검 결과를 이만큼 더 기다림
HEALTH = BASE / "health.json"
EXIT_HEALTH = 99                          # 점검 실패로 시작기가 끈 경우 (되돌린 뒤 다시 켬)


def note(msg: str) -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _move_set(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for name in SWAP:
        s = src / name
        if s.exists():
            d = dst / name
            if d.exists():
                shutil.rmtree(d) if d.is_dir() else d.unlink()
            shutil.move(str(s), str(d))


def _copy_set(src: Path, dst: Path) -> None:
    """폴더를 옮기지 않고 덮어씀. 다른 프로그램이 폴더를 '작업 폴더'로 잡고 있어도 됨."""
    dst.mkdir(parents=True, exist_ok=True)
    for name in SWAP:
        s = src / name
        if not s.exists():
            continue
        d = dst / name
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)


def _block(version, reason: str) -> None:
    try:
        BLOCKED.write_text(json.dumps({"version": version, "reason": reason, "at": time.time()},
                                      ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _req_hash(folder: Path) -> str:
    p = folder / "requirements.txt"
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def _pip(python: str) -> bool:
    exe = Path(python).with_name("python.exe") if os.name == "nt" else Path(python)
    r = subprocess.run([str(exe), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r",
                        str(PROG / "requirements.txt")], capture_output=True, text=True)
    if r.returncode != 0:
        note("부품 설치 실패: " + (r.stderr or "")[-400:])
    return r.returncode == 0


def _wait_free(folder: Path, tries: int = 20) -> bool:
    """설정 창이나 이전 비서가 막 꺼지는 중이면 폴더가 잠겨 있으니 잠깐 기다림."""
    if not folder.exists():
        return True
    probe = folder.with_name(folder.name + "_check")
    for _ in range(tries):
        try:
            folder.rename(probe)
            probe.rename(folder)
            return True
        except OSError:
            time.sleep(0.5)
    return False


def apply_update(python: str) -> bool:
    if not (READY.exists() and STAGE.exists()):
        return False
    try:
        info = json.loads(READY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        info = {}
    old_req = _req_hash(PROG)
    if BACKUP.exists():
        shutil.rmtree(BACKUP, ignore_errors=True)
    if _wait_free(PROG / "app"):
        try:
            _move_set(PROG, BACKUP)
            _move_set(STAGE, PROG)
        except OSError as e:
            note(f"바꾸기 실패, 되돌림: {e}")
            rollback()
            _block(info.get("version"), "move")
            return False
    else:
        # 비서가 켠 크롬·게임 등이 폴더를 잡고 있음 -> 옮기지 않고 덮어쓰기
        note("프로그램 폴더를 다른 프로그램이 쓰고 있어서 덮어쓰기로 바꿔요")
        try:
            _copy_set(PROG, BACKUP)
            _copy_set(STAGE, PROG)
        except OSError as e:
            note(f"덮어쓰기 실패, 되돌림: {e}")
            try:
                _copy_set(BACKUP, PROG)
            except OSError as e2:
                note(f"되돌리기도 실패: {e2}")
            _block(info.get("version"), "locked")
            return False
    BLOCKED.unlink(missing_ok=True)
    shutil.rmtree(STAGE, ignore_errors=True)
    READY.unlink(missing_ok=True)
    if _req_hash(PROG) != old_req and not _pip(python):
        rollback()
        return False
    TRIAL.write_text(json.dumps({"version": info.get("version"), "at": time.time()}), encoding="utf-8")
    note(f"새 버전 {info.get('version')} 적용")
    return True


def rollback() -> None:
    if not BACKUP.exists():
        note("되돌릴 이전 버전이 없어요")
        return
    tmp = BASE / "update_failed"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        _move_set(PROG, tmp)
        _move_set(BACKUP, PROG)
    except OSError:
        _copy_set(BACKUP, PROG)   # 폴더가 잡혀 있으면 덮어써서 되돌림
    shutil.rmtree(BACKUP, ignore_errors=True)
    TRIAL.unlink(missing_ok=True)
    note("새 버전이 바로 꺼져서 이전 버전으로 되돌렸어요")


def run_once(python: str, extra: list[str]) -> tuple[int, float]:
    env = dict(os.environ, CLAUDE_VOICE_LAUNCHER="1")
    start = time.time()
    err = open(BASE / "app_errors.txt", "a", encoding="utf-8", errors="replace")
    err.write(time.strftime("\n--- %Y-%m-%d %H:%M:%S 시작\n"))
    err.flush()
    p = subprocess.Popen([python, str(PROG / "app" / "main.py"), *extra], cwd=str(PROG / "app"), env=env,
                         stdout=subprocess.DEVNULL, stderr=err)
    trial_cleared = False
    while p.poll() is None:
        time.sleep(1)
        if trial_cleared or not TRIAL.exists() or time.time() - start <= TRIAL_SEC:
            continue
        verdict = trial_health(start)
        if verdict is None and time.time() - start <= TRIAL_SEC + HEALTH_WAIT:
            continue                            # 점검 결과를 조금 더 기다림
        if verdict is False:
            note("새 버전 스스로 점검에서 노치나 비서 일꾼이 실패해서 이전 버전으로 되돌려요")
            p.terminate()
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
            err.close()
            rollback()
            return EXIT_HEALTH, time.time() - start
        TRIAL.unlink(missing_ok=True)           # 1분 넘게 잘 돌고 점검도 괜찮으면 합격 (점검이 없는 예전 판은 1분만)
        trial_cleared = True
    err.close()
    return p.returncode, time.time() - start


def trial_health(start: float) -> bool | None:
    """이번에 켠 프로그램의 점검 결과: True 합격, False 꼭 필요한 것 실패, None 아직 없음."""
    try:
        h = json.loads(HEALTH.read_text(encoding="utf-8"))
        trial = json.loads(TRIAL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if float(h.get("at") or 0) < start - 5:
        return None                              # 지난번 점검 결과
    if trial.get("version") and h.get("version") not in (trial.get("version"), None):
        return None
    return bool(h.get("critical_ok"))


def tell_user() -> None:
    """계속 꺼질 때 조용히 멈추지 않고 알림 창을 띄우고 기록 폴더를 엶."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, "클로드 음성비서가 켜지자마자 계속 꺼져서 멈췄어요.\n\n"
                  "열리는 폴더의 update_log.txt, app_errors.txt 와\n"
                  "%APPDATA%\\ClaudeVoice\\logs 폴더의 assistant.log, crash.log 를 보내 주세요.",
            "클로드 음성비서", 0x40)
        os.startfile(str(BASE))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def leave_program_folder() -> None:
    """바로가기가 program\\app 을 '작업 폴더'로 켜도, 시작기가 그 폴더를 잡고 있지 않게 바깥으로 나감.
    (윈도우는 어떤 프로그램의 작업 폴더인 폴더를 옮기지 못해서 업데이트가 막혔음)"""
    try:
        os.chdir(str(BASE))
    except OSError:
        try:
            os.chdir(str(Path.home()))
        except OSError:
            pass


def _in_job() -> bool:
    """다른 프로그램(터미널·원격 작업 창 등)이 묶어 둔 '작업 그룹' 안에서 켜졌는지."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        res = wintypes.BOOL()
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = wintypes.HANDLE
        if not k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(res)):
            return False
        return bool(res.value)
    except Exception:  # noqa: BLE001
        return False


def break_away(python: str) -> bool:
    """작업 그룹 안에서 켜졌으면, 그걸 켠 프로그램이 꺼질 때 비서까지 같이 꺼지지 않게
    따로 떨어진 시작기를 새로 켜고 나는 끝냄. 떨어질 수 없으면 그대로 켬."""
    if os.name != "nt" or "--detached" in sys.argv or not _in_job():
        return False
    flags = 0x01000000 | 0x00000008 | 0x00000200   # 작업 그룹에서 빠져나옴 | 창 없이 따로 | 새 그룹
    try:
        subprocess.Popen([python, str(Path(__file__).resolve()), "--detached"], cwd=str(BASE),
                         creationflags=flags, close_fds=True)
    except OSError as e:
        note(f"따로 떨어져 켜지 못해서 그대로 켜요: {e}")
        return False
    note("다른 프로그램에 묶여 켜져서, 따로 떨어진 시작기로 다시 켰어요")
    return True


def main() -> None:
    leave_program_folder()
    python = sys.executable
    if os.name == "nt" and python.lower().endswith("python.exe"):
        w = Path(python).with_name("pythonw.exe")
        python = str(w) if w.exists() else python
    if break_away(python):
        return
    note(f"시작기 켜짐 (번호 {os.getpid()})")
    apply_update(python)               # 켤 때 받아 둔 게 있으면 먼저 적용
    crashes: list[float] = []
    extra: list[str] = []
    while True:
        code, ran = run_once(python, extra)
        extra = []
        if code == EXIT_UPDATE:
            apply_update(python)
            continue
        if code == EXIT_RESTART:
            extra = ["--restart"]
            continue
        if code == EXIT_HEALTH:
            continue
        if code == 0:
            note(f"비서가 끄기로 꺼짐 (코드 0, {ran:.0f}초), 시작기도 끝냄")
            return
        note(f"프로그램이 오류로 꺼짐 (코드 {code} / {code & 0xFFFFFFFF:#x}, {ran:.0f}초)")
        if TRIAL.exists() and ran < TRIAL_SEC:
            rollback()
            continue
        crashes = [t for t in crashes if time.time() - t < 600] + [time.time()]
        if len(crashes) >= 3:
            note("10분 안에 3번 꺼져서 다시 켜지 않아요")
            tell_user()
            return
        time.sleep(3)


if __name__ == "__main__":
    main()
