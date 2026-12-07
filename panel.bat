@echo off
rem Double-click launcher for the desktop panel (Windows).
rem Pure ASCII on purpose: the repo path may contain CJK characters, and cmd
rem decodes this file with the local codepage.
rem
rem It goes through tools\launch.py instead of panel.py: pythonw has no console,
rem so a missing PySide6 would look like "double-clicked, nothing happened".
rem launch.py catches that case, logs it and shows a box.
rem
rem The interpreter choice stays dumb here -- pyw, then pythonw, then python --
rem because launch.py is the only place that can tell whether an interpreter
rem really has PySide6. If the one we started turns out to be a stub (the
rem Microsoft Store alias behaves exactly like that: it starts nothing and says
rem nothing), launch.py re-execs itself with an interpreter that does have it.
rem
rem Pass --check to run the off-screen self-test instead of the window; the
rem result lands in state\check-ok.txt.
setlocal
cd /d "%~dp0"

if not exist "tools\launch.py" (
  echo [ERROR] tools\launch.py not found next to this file.
  pause
  exit /b 1
)

set "PYW="
where pyw.exe >nul 2>&1 && set "PYW=pyw -3"
if not defined PYW where pythonw.exe >nul 2>&1 && set "PYW=pythonw"
if not defined PYW set "PYW=python"

start "" %PYW% "%~dp0tools\launch.py" %*
endlocal
