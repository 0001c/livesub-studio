$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$outDir = Join-Path $scriptDir "bin"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    throw "Cannot find Windows .NET C# compiler at $csc"
}

$src = Join-Path $scriptDir "Program.cs"
$outExe = Join-Path $outDir "wasapi_capture.exe"

& $csc /nologo /optimize+ /platform:x64 /target:exe /out:$outExe $src
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe compilation failed with exit code $LASTEXITCODE"
}

Write-Host "Built $outExe ($([math]::Round((Get-Item $outExe).Length / 1KB, 1)) KB)"
