@echo off
title CHARUSAT AI EDITOR
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Run setup.ps1 first.
    pause
    exit /b 1
)

echo Starting CHARUSAT AI EDITOR at http://127.0.0.1:8787 ...
start "" /b cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:8787"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1"
if errorlevel 1 (
    echo.
    echo [ERROR] Server stopped with an error.
    pause
)
