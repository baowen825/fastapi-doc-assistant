@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 -B start_demo.py --plugin %*
if errorlevel 1 pause
