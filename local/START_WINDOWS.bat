@echo off
setlocal
cd /d "%~dp0"
set "POE_EXILENCE_PYTHON=%LOCALAPPDATA%\PoEAnalytics\exilence-venv\Scripts\python.exe"
if exist "%POE_EXILENCE_PYTHON%" (
 "%POE_EXILENCE_PYTHON%" -E -s app.py --exilence --open
) else (
 where py >nul 2>nul
 if not errorlevel 1 (
  py -3 -E -s app.py --exilence --open
 ) else (
  python -E -s app.py --exilence --open
 )
)
if errorlevel 1 echo Install Python 3.10+ from https://www.python.org/downloads/ and try again.
pause
