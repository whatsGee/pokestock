@echo off
title PokeStock
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed.
  echo 1. Go to https://www.python.org/downloads/  and click Download.
  echo 2. Run the installer and TICK the box "Add python.exe to PATH".
  echo 3. Double-click run.bat again.
  pause
  exit /b 1
)

if not exist .venv (
  echo First run: setting things up, this takes a few minutes...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
set CONFIG=data\config.yaml
if not defined STATE_DB set STATE_DB=data\state.db
set PORT=8787
if not exist data mkdir data

echo.
echo PokeStock is running. Dashboard: http://localhost:8787
echo Keep this window open. Close it to stop monitoring.
echo.
start "" http://localhost:8787
python -m app.main
pause
