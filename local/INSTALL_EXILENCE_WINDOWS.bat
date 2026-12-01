@echo off
setlocal
cd /d "%~dp0"
set "POE_EXILENCE_VENV=%LOCALAPPDATA%\PoEAnalytics\exilence-venv"
echo Install the optional Exilence dependency from PyPI into a private Python environment?
choice /M "Continue"
if errorlevel 2 exit /b 0
where py >nul 2>nul
if not errorlevel 1 (
 py -3 -E -s -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
 if errorlevel 1 goto failed
 py -3 -E -s -m venv "%POE_EXILENCE_VENV%"
) else (
 python -E -s -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
 if errorlevel 1 goto failed
 python -E -s -m venv "%POE_EXILENCE_VENV%"
)
if errorlevel 1 goto failed
"%POE_EXILENCE_VENV%\Scripts\python.exe" -E -s -m pip install --only-binary=:all: -r requirements-exilence.txt
if errorlevel 1 goto failed
echo Installed. Double-click START_WINDOWS.bat to continue.
pause
exit /b 0
:failed
echo Setup failed. Check Python 3.10+ and access to PyPI. START_WINDOWS.bat still works in ordinary mode.
pause
exit /b 1
