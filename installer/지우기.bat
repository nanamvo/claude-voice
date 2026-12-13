@echo off
chcp 65001 >nul
set VPY=%LOCALAPPDATA%\ClaudeVoice\venv\Scripts\python.exe
set PROG=%LOCALAPPDATA%\ClaudeVoice\program
echo 클로드 음성비서를 지웁니다. 설정과 배운 명령(%APPDATA%\ClaudeVoice)은 남겨 둡니다.
choice /c YN /m "정말 지울까요"
if errorlevel 2 exit /b
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object { $_.CommandLine -like '*ClaudeVoice*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
"%VPY%" "%PROG%\app\install_tools.py" remove
rmdir /s /q "%LOCALAPPDATA%\ClaudeVoice"
echo 다 지웠어요.
pause
