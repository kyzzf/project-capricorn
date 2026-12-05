@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"
set "PID_FILE=%TEMP%\capri-companion.pid"
set "LOG_FILE=%TEMP%\capri-companion.log"

if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
    echo [CAPRI] `uv` was not found on PATH.
    echo Install uv in PowerShell:
    echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [CAPRI] First run on Windows: installing dependencies via uv sync...
    uv sync
    if errorlevel 1 (
        echo [CAPRI] uv sync failed. See errors above.
        pause
        exit /b 1
    )
)

if exist "%PID_FILE%" (
    set /p OLD_PID=<"%PID_FILE%"
    if not "!OLD_PID!"=="" (
        echo Stopping previous CAPRI process ^(PID !OLD_PID!^)...
        taskkill /PID !OLD_PID! /T /F >nul 2>nul
    )
    del /f /q "%PID_FILE%" >nul 2>nul
)

echo Launching CAPRI on your Windows taskbar (Claude Haiku CLI + local voice + T3 Code bridge)...
echo Log: %LOG_FILE%

set "PYW=%~dp0.venv\Scripts\pythonw.exe"
set "PY=%~dp0.venv\Scripts\python.exe"

if exist "%PYW%" (
    powershell -NoProfile -Command "$p = Start-Process -FilePath '%PYW%' -ArgumentList 'main.py','--mode','desktop' -WorkingDirectory '%CD%' -RedirectStandardOutput '%LOG_FILE%' -RedirectStandardError '%TEMP%\capri-companion.err.log' -PassThru; Set-Content -Path '%PID_FILE%' -Value $p.Id; Write-Host ('CAPRI desktop companion is live (PID ' + $p.Id + ').')"
) else (
    powershell -NoProfile -Command "$p = Start-Process -FilePath '%PY%' -ArgumentList 'main.py','--mode','desktop' -WorkingDirectory '%CD%' -WindowStyle Hidden -RedirectStandardOutput '%LOG_FILE%' -RedirectStandardError '%TEMP%\capri-companion.err.log' -PassThru; Set-Content -Path '%PID_FILE%' -Value $p.Id; Write-Host ('CAPRI desktop companion is live (PID ' + $p.Id + ').')"
)
endlocal
