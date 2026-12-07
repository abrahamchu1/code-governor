@echo off
rem Double-click launcher for the desktop panel (Windows).
rem Pure ASCII on purpose: the repo path may contain CJK characters, and cmd
rem decodes this file with the local codepage.
rem
rem It goes through tools\launch.py instead of panel.py: pythonw has no console,
rem so a missing PySide6 would look like "double-clicked, nothing happened".
rem launch.py catches the error, writes state\launch-error.log and shows a box.
setlocal
cd /d "%~dp0"
set "PYW=pythonw"
where pythonw.exe >nul 2>&1 || set "PYW=python"
if not exist "tools\launch.py" (
  echo [ERROR] tools\launch.py not found next to this file.
  pause
  exit /b 1
)
start "" "%PYW%" "%~dp0tools\launch.py"
endlocal
