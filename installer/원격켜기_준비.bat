@echo off
chcp 65001 >nul
rem 원격 켜기 준비: 관리자 권한 확인 창이 뜨면 '예'를 눌러 주세요.
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%~dp0wol_setup.ps1'"
