$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$py = Join-Path $root ".venv\Scripts\python.exe"
$helper = Join-Path $root "audio-helper\bin\wasapi_capture.exe"

if (-not (Test-Path $helper)) {
    Write-Host "Building WASAPI audio helper..."
    & powershell -ExecutionPolicy Bypass -File (Join-Path $root "audio-helper\build.ps1")
}

if (-not (Test-Path $py)) {
    Write-Host "Installing Python environment via uv..."
    Push-Location $root
    uv sync --python 3.12
    Pop-Location
}

Write-Host "Starting LiveSub Studio (Overlay + Tray + Web Console http://127.0.0.1:18923)..."
& $py (Join-Path $root "desktop\overlay_app.py")
