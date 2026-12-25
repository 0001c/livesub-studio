param(
    [ValidateSet("enable", "disable", "status")]
    [string]$Action = "enable"
)

$ErrorActionPreference = "Stop"
$regPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$valueName = "LiveSubStudio"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$vbsPath = Join-Path $scriptDir "launch_silent.vbs"

if ($Action -eq "enable") {
    $cmd = "wscript.exe `"$vbsPath`""
    Set-ItemProperty -Path $regPath -Name $valueName -Value $cmd
    Write-Host "Autostart enabled: $cmd"
} elseif ($Action -eq "disable") {
    Remove-ItemProperty -Path $regPath -Name $valueName -ErrorAction SilentlyContinue
    Write-Host "Autostart disabled."
} else {
    $cur = (Get-ItemProperty -Path $regPath -Name $valueName -ErrorAction SilentlyContinue).$valueName
    if ($cur) {
        Write-Host "Autostart is enabled: $cur"
    } else {
        Write-Host "Autostart is not enabled."
    }
}
