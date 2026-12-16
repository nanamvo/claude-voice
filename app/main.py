"""클로드 음성비서 실행 파일. (설치하면 윈도우 시작 시 자동 실행)"""
from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import APP_DIR, data_dir, load_settings, models_dir, save_settings  # noqa: E402

IS_WIN = sys.platform == "win32"


def setup_logging() -> Path:
    log_dir = data_dir() / "logs"
    log_dir.mkdir(exist_ok=True)
    handler = RotatingFileHandler(log_dir / "assistant.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()],
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    return log_dir


PORT = 47391


def single_instance() -> socket.socket | None:
    """이미 실행 중이면 None (두 번 켜지지 않게). 재시작 직후를 위해 잠깐 기다려 봄."""
    import time
    for _ in range(12):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", PORT))
            s.listen(1)
            return s
        except OSError:
            s.close()
            if "--restart" not in sys.argv:
                return None
            time.sleep(0.5)
    return None


def _safe_stop(bot) -> None:
    try:
        bot.stop()
    except Exception:  # noqa: BLE001
        logging.getLogger("main").exception("다시 시작 전 멈추기 실패 (그래도 다시 켬)")


def request_restart() -> bool:
    """설정 창에서 '저장'하면 실행 중인 비서에게 다시 시작하라고 알림."""
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1) as c:
            c.sendall(b"restart")
        return True
    except OSError:
        return False


def restart_self() -> None:
    py = sys.executable
    subprocess.Popen([py, str(Path(__file__).resolve()), "--restart"])


def dpi_aware() -> None:
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def open_settings() -> None:
    py = sys.executable
    if IS_WIN and py.lower().endswith("python.exe"):
        py = py[:-10] + "pythonw.exe"
    subprocess.Popen([py, str(APP_DIR / "settings_gui.py")])


def tray_icon_image():
    from PIL import Image, ImageDraw
    from pathlib import Path
    cfg = Path(__file__).resolve().parent.parent / "config"
    choice = str(load_settings().get("app_icon", "빛실"))  # 빛실 = 설정 창 로고와 같은 금빛 빛 실 (예전 시안 1·3 도 남겨 둠)
    png = cfg / "icons" / f"아이콘{choice}_tray.png"
    if not png.exists():
        png = cfg / "icons" / f"아이콘{choice}.png"
    if not png.exists():
        png = cfg / "claude_voice.png"
    if png.exists():
        try:
            return Image.open(png).convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 14, 62, 50), radius=18, fill=(0, 0, 0, 255), outline=(60, 60, 64, 255), width=2)
    d.ellipse((12, 24, 28, 40), fill=(217, 119, 87, 255))
    for i, hgt in enumerate((6, 12, 16, 10, 6)):
        x = 36 + i * 5
        d.line((x, 32 - hgt / 2, x, 32 + hgt / 2), fill=(245, 245, 247, 255), width=3)
    return img


def leave_program_folder() -> None:
    """작업 폴더를 프로그램 폴더 밖으로 옮김. 비서가 켠 크롬·게임이 이 작업 폴더를 물려받아
    프로그램 폴더를 잡고 있으면 업데이트를 바꿔 끼울 수 없어서."""
    try:
        os.chdir(str(data_dir()))
    except OSError:
        try:
            os.chdir(str(Path.home()))
        except OSError:
            pass


def refresh_launcher(log) -> None:
    """서명된 업데이트에 든 새 시작기(app/launcher_next.py)로 launcher.py 를 바꿈."""
    new = APP_DIR / "launcher_next.py"
    old = APP_DIR.parent / "launcher.py"
    try:
        data = new.read_bytes()
        if not data or (old.exists() and old.read_bytes() == data):
            return
        tmp = old.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, old)
        log.info("시작기(launcher.py)를 새 것으로 바꿨어요")
    except OSError as e:
        log.info("시작기 바꾸기는 다음에: %s", e)


def main() -> None:
    log_dir = setup_logging()
    log = logging.getLogger("main")
    leave_program_folder()
    refresh_launcher(log)
    lock = single_instance()
    if lock is None:
        log.info("이미 실행 중이라 종료합니다")
        return
    dpi_aware()

    settings = load_settings()
    if not (models_dir() / "vosk-model-small-ko-0.22").exists():
        log.error("음성인식 모델이 없습니다. install.bat 을 다시 실행해 주세요.")

    import tkinter as tk

    from assistant import Assistant
    from overlay import Overlay

    root = tk.Tk()
    root.withdraw()
    overlay = Overlay(root, settings, on_settings=open_settings, save_settings=save_settings)
    bot = Assistant(ui=overlay, settings=settings)
    overlay.on_tap = lambda: bot.on_gesture("stop")  # 노치 한 번 누르기 = 말 멈추기
    bot.start()
    # 휴대폰에서 쓰기(집 PC + Tailscale)를 켜 뒀으면 이 PC 안 서버도 함께 켬
    try:
        import phone_local
        phone_local.autostart()
    except Exception:  # noqa: BLE001
        log.exception("휴대폰용 서버 준비 실패")
    # 클로드 서버에 '손님'으로 붙기 (설정에 서버 주소가 있을 때만. 휴대폰·웹에서 PC 조작을 부탁할 수 있게)
    link = None

    def try_link() -> None:
        """서버 주소와 열쇠가 있으면 붙음. 설정 창에서 번호로 연결하면 다시 켜지 않아도 1분 안에 붙음."""
        nonlocal link
        if link is not None:
            return
        try:
            url = str(load_settings().get("server_url", "")).strip()
            if not url:
                return
            import server_link
            if not server_link.token():
                return
            new = server_link.Link(bot, url)
            if new.start():
                link = new
                bot.link = new
        except Exception:  # noqa: BLE001
            log.exception("서버 연결 준비 실패 (비서는 그대로 씀)")

    def watch_link() -> None:
        try_link()
        if link is None:
            root.after(60000, watch_link)

    # 스스로 점검 (켜짐·노치·마이크·받아쓰기). 결과는 버전·통과 여부·짧은 오류만, 서버에 붙어 있으면 서버에도
    try:
        import self_check
        self_check.start(root, overlay, bot, settings,
                         on_done=lambda h: link.send_health(h) if link is not None else None)
    except Exception:  # noqa: BLE001
        log.exception("스스로 점검 준비 실패")
    try_link()

    exit_code = [0]
    under_launcher = os.environ.get("CLAUDE_VOICE_LAUNCHER") == "1"

    def quit_all(*_):
        log.info("끄기를 눌러 종료합니다")
        bot.stop()
        root.after(0, root.destroy)

    # 자동 업데이트: 받아 두었다가 비서가 쉬고 있을 때 바꿔 끼움 (launcher.py 가 교체)
    import updater
    pending_update = [updater.ready_version()]

    ready_at = [time.time() if pending_update[0] else 0.0]

    def on_update_ready(version: str) -> None:
        if version != pending_update[0]:
            ready_at[0] = time.time()
        pending_update[0] = version

    bot.request_update_restart = lambda: apply_update_now()

    def apply_update_now() -> None:
        if not under_launcher:
            return
        log.info("새 버전 %s 적용을 위해 다시 켭니다", pending_update[0])
        exit_code[0] = updater.EXIT_UPDATE
        bot.stop()
        root.after(0, root.destroy)

    def idle_for_update() -> None:
        if pending_update[0] and updater.blocked_version() == pending_update[0]:
            # 지난번에 못 바꿔 끼웠으면 1분마다 다시 꺼졌다 켜지지 않고, 다음에 켤 때 다시 해 봄
            root.after(15 * 60 * 1000, idle_for_update)
            return
        if not ready_at[0] and pending_update[0]:
            ready_at[0] = time.time()
        # 받은 지 10분이 지나면 주변 소리(영상·음악)는 무시하고, 비서와 1분 동안 주고받은 게 없으면 바꿔 끼움
        loose = bool(ready_at[0]) and time.time() - ready_at[0] > 600
        if pending_update[0] and under_launcher and bot.is_idle(60, ignore_sound=loose):
            apply_update_now()
            return
        root.after(15000, idle_for_update)

    root.after(60000, watch_link)

    auto = updater.AutoUpdater(settings, on_update_ready)
    auto.start()
    root.after(30000, idle_for_update)

    # 어디서든 누르면 멈추는 단축키 (설정 stop_hotkey, 기본 Ctrl+Alt+Q)
    try:
        import hotkey
        hotkey.start(str(settings.get("stop_hotkey", "ctrl+alt+q")), lambda: bot.stop_everything("단축키"))
    except Exception:
        log.exception("멈춤 단축키를 걸지 못했어요")

    # 작업 표시줄 오른쪽 아래(트레이) 아이콘
    try:
        import pystray

        def toggle_pause(icon, item):
            bot.set_paused(not bot.paused)

        def popup(icon, item):
            root.after(0, overlay._show_popup_idle)
            overlay.mode = "popup"

        def open_logs(icon, item):
            if IS_WIN:
                os.startfile(str(log_dir))

        menu = pystray.Menu(
            pystray.MenuItem("설정 열기", lambda i, it: open_settings(), default=True),
            pystray.MenuItem("지금 멈추기 (말·작업 모두)", lambda i, it: bot.stop_everything("트레이")),
            pystray.MenuItem("팝업 창으로 보기", popup),
            pystray.MenuItem("잠시 쉬기 (마이크 끄기)", toggle_pause, checked=lambda it: bot.paused),
            pystray.MenuItem("기록 폴더 열기", open_logs),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("끄기", lambda i, it: (i.stop(), quit_all())),
        )
        icon = pystray.Icon("claude_voice", tray_icon_image(), "클로드 음성비서", menu)
        icon.run_detached()
    except Exception:
        log.exception("트레이 아이콘을 만들지 못했어요")

    # 처음 켰는데 API 키가 없으면 설정 창을 띄움
    if not settings.get("anthropic_api_key") and not settings.get("_seen_setup"):
        settings["_seen_setup"] = True
        save_settings(settings)
        threading.Timer(2.0, open_settings).start()

    # 마이크 문제를 화면에 알림
    def check_mic():
        if bot.listener and bot.listener.error:
            overlay.show("error", reply=bot.listener.error)
        root.after(10000, check_mic)
    root.after(8000, check_mic)

    def control_server():
        while True:
            try:
                conn, _ = lock.accept()
                msg = conn.recv(64)
                conn.close()
            except OSError:
                return
            if msg == b"update":
                # 설정 창의 '업데이트' 버튼: 받아 둔 새 버전으로 바꾸고 다시 켜기
                pending_update[0] = updater.ready_version()
                if not pending_update[0]:
                    continue
                log.info("업데이트 버튼으로 새 버전 %s 적용", pending_update[0])
                lock.close()
                if under_launcher:
                    root.after(0, apply_update_now)
                else:
                    # 예전 바로가기로 켜져 있었으면: launcher 를 켜 두고 나는 꺼짐 (launcher 가 바꿔 끼움)
                    updater.start_launcher()
                    root.after(0, quit_all)
                return
            if msg == b"restart":
                log.info("설정이 바뀌어 다시 시작합니다")
                # 멈추는 데 걸리거나 오류가 나도 꼭 다시 켜지게 (예전엔 여기서 멈추면 새 설정이 안 들어갔음)
                stopper = threading.Thread(target=_safe_stop, args=(bot,), daemon=True)
                stopper.start()
                stopper.join(3)
                try:
                    lock.close()
                except OSError:
                    pass
                if under_launcher:
                    exit_code[0] = updater.EXIT_RESTART   # launcher 가 다시 켬
                else:
                    restart_self()
                root.after(0, root.destroy)
                threading.Timer(6, lambda: os._exit(exit_code[0])).start()   # 창이 안 닫혀도 꺼지게
                return
    threading.Thread(target=control_server, daemon=True).start()

    root.mainloop()
    log.info("비서 종료 (코드 %s)", exit_code[0])
    auto.stop()
    logging.shutdown()
    os._exit(exit_code[0])


if __name__ == "__main__":
    # 창 없이(pythonw) 돌 때 오류가 사라지지 않게 기록 파일에 남김
    import faulthandler
    (data_dir() / "logs").mkdir(parents=True, exist_ok=True)
    _crash = open(data_dir() / "logs" / "crash.log", "a", encoding="utf-8")
    faulthandler.enable(file=_crash)
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        logging.getLogger("main").exception("시작 중 오류로 꺼짐")
        os._exit(1)
