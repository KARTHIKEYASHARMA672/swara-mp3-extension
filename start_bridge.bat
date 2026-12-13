@echo off
setlocal
cd /d "%~dp0"

set "PY_EXE=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"

echo [SwaraMP3] Checking/starting local bridge at http://127.0.0.1:18765 ...
"%PY_EXE%" "%~dp0native_host\native_host.py" --cli ensure_server
if errorlevel 1 (
    echo [SwaraMP3] Failed to start bridge server.
    exit /b 1
)

echo [SwaraMP3] Bridge is running.
exit /b 0
