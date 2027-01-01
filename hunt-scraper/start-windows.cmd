@echo off
rem Starts the hunt scraper. The first time, asks you to fill in .env.
cd /d "%~dp0"
set "UV=uv"
where uv >nul 2>nul || set "UV=%USERPROFILE%\.local\bin\uv.exe"
if not exist .env (
  copy .env.example .env >nul
  echo Fill in HUNT_USERNAME and HUNT_PASSWORD, save, and close Notepad.
  notepad .env
)
"%UV%" run hunt-scraper --open %*
pause
