@echo off
setlocal
cd /d "%~dp0"

set "PY_EXE=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"

echo [SwaraMP3] Stopping local bridge...
"%PY_EXE%" "%~dp0native_host\native_host.py" --cli stop_server
if errorlevel 1 (
    echo [SwaraMP3] Failed to stop bridge server cleanly.
    exit /b 1
)

echo [SwaraMP3] Bridge stopped.
exit /b 0
