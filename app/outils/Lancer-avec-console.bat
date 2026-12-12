@echo off
chcp 65001 >nul
title Stream Deck mobile (console)
cd /d "%~dp0\..\.."
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 app\server.py --console %*
) else (
  python app\server.py --console %*
)
pause