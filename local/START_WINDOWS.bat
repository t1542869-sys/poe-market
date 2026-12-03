@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -E -s app.py --open
) else (
  python -E -s app.py --open
)
if errorlevel 1 echo Install Python 3.10+ from https://www.python.org/downloads/ and try again.
pause
