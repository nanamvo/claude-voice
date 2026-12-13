@echo off
chcp 65001 >nul
echo 웹캠 손동작(미리보기)에 필요한 프로그램을 깝니다. 약 100MB, 몇 분 걸릴 수 있어요.
echo 웹캠 화면은 컴퓨터 안에서만 쓰고 저장하거나 보내지 않아요.
set "BASE=%LOCALAPPDATA%\ClaudeVoice"
if not exist "%BASE%\venv\Scripts\python.exe" (
  echo 먼저 설치하기.bat 으로 비서를 설치해 주세요.
  pause
  exit /b 1
)
"%BASE%\venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q "mediapipe>=0.10.14,<0.11" opencv-python
if errorlevel 1 (
  echo 설치에 실패했어요. 인터넷 연결을 확인하고 다시 실행해 주세요.
  pause
  exit /b 1
)
"%BASE%\venv\Scripts\python.exe" "%BASE%\program\app\install_tools.py" webcam
echo 끝났어요. 트레이 아이콘에서 비서를 껐다 켜면 손동작이 켜집니다.
pause
