#!/usr/bin/env pwsh
# Interactive Windows PowerShell launcher for CAPRI (shows live stdout/stderr while testing on Windows).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$pidFile = Join-Path $env:TEMP "capri-companion.pid"
if (Test-Path $pidFile) {
    $oldPid = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($oldPid) {
        Write-Host "Stopping previous CAPRI process (PID $oldPid)..."
        Stop-Process -Id $oldPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
}

if (Test-Path "$env:USERPROFILE\.local\bin\uv.exe") {
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "uv not found on PATH. Install it with: irm https://astral.sh/uv/install.ps1 | iex"
    exit 1
}

if (-not (Test-Path ".venv")) {
    Write-Host "[CAPRI] First run: syncing Python environment..."
    uv sync
}

Write-Host "[CAPRI] Starting desktop overlay on Windows (Ctrl+C to stop)..."
$PID | Out-File -FilePath $pidFile -Encoding ascii
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
try {
    if (Test-Path $venvPy) {
        & $venvPy main.py --mode desktop @args
    } else {
        uv run --no-sync python main.py --mode desktop @args
    }
} finally {
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
}
