$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $root

try {
    Write-Host "[1/4] Building C# WASAPI process loopback helper..."
    & powershell -ExecutionPolicy Bypass -File (Join-Path $root "audio-helper\build.ps1")

    Write-Host "[2/4] Building React Web Console..."
    Push-Location (Join-Path $root "web")
    pnpm build
    Pop-Location

    Write-Host "[3/4] Ensuring PyInstaller build tooling..."
    uv sync --extra build --python 3.12

    $py = Join-Path $root ".venv\Scripts\python.exe"
    $sitePackages = & $py -c "import sysconfig; print(sysconfig.get_paths()['purelib'])"
    $fwAssets = Join-Path $sitePackages "faster_whisper\assets"
    $staticDir = Join-Path $root "backend\livesub\static"
    $helperExe = Join-Path $root "audio-helper\bin\wasapi_capture.exe"

    $addDataArgs = @(
        "--add-data", "$staticDir;static",
        "--add-binary", "$helperExe;bin"
    )

    if (Test-Path $fwAssets) {
        $addDataArgs += @("--add-data", "$fwAssets;faster_whisper/assets")
    }

    # Include NVIDIA cuBLAS / cuDNN runtime DLLs so CUDA works out-of-the-box on target Windows PCs
    $nvRoot = Join-Path $sitePackages "nvidia"
    foreach ($sub in @("cublas", "cudnn", "cuda_nvrtc")) {
        $binDir = Join-Path $nvRoot "$sub\bin"
        if (Test-Path $binDir) {
            $addDataArgs += @("--add-binary", "$binDir\*.dll;nvidia/$sub/bin")
        }
    }

    Write-Host "[4/4] Packaging standalone portable LiveSubStudio..."
    $distDir = Join-Path $root "dist"
    $workDir = Join-Path $root "build\pyinstaller"

    & $py -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --onedir `
        --name "LiveSubStudio" `
        --distpath $distDir `
        --workpath $workDir `
        --paths (Join-Path $root "backend") `
        --collect-submodules "livesub" `
        --collect-submodules "faster_whisper" `
        --collect-submodules "ctranslate2" `
        --collect-submodules "yt_dlp" `
        --hidden-import "uvicorn.logging" `
        --hidden-import "uvicorn.loops.auto" `
        --hidden-import "uvicorn.protocols.http.auto" `
        --hidden-import "uvicorn.protocols.websockets.auto" `
        --hidden-import "uvicorn.lifespan.on" `
        @addDataArgs `
        (Join-Path $root "desktop\overlay_app.py")

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller packaging failed with exit code $LASTEXITCODE"
    }

    $outFolder = Join-Path $distDir "LiveSubStudio"
    Write-Host ""
    Write-Host "Portable build complete!"
    Write-Host "Output folder: $outFolder"
    Write-Host "Executable   : $(Join-Path $outFolder 'LiveSubStudio.exe')"
    Write-Host "Tip: If copying to another PC without FFmpeg in PATH, drop ffmpeg.exe into $outFolder."
} finally {
    Pop-Location
}
