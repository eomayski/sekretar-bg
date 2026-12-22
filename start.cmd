@echo off
chcp 65001 >nul
title Sekretar
cd /d "%~dp0"
.venv\Scripts\python -X utf8 -m sekretar.run
pause
