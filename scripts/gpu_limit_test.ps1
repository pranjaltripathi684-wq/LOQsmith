# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# gpu_limit_test.ps1 - does the NVIDIA driver's Current Power Limit follow LOQsmith's GPU settings?
# No GPU load needed. Changes gpu_tgp / gpu_boost one at a time, reads the driver's limits,
# and restores everything at the end. Takes about 1 minute.
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\gpu_limit_test.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\gpu_limit_test_log.txt"
"LOQsmith GPU limit test  $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Note($text) { $text | Out-File $log -Append -Encoding utf8 }
function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    Note "`n===== $label ====="
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}
function Limits($label) {
    Start-Sleep -Seconds 5
    Write-Host "Reading driver limits: $label"
    Note "`n----- nvidia-smi limits: $label -----"
    & nvidia-smi -q -d POWER 2>&1 | Select-String -Pattern "Power Limit|Power Draw" |
        ForEach-Object { $_.Line.Trim() } | Out-File $log -Append -Encoding utf8
}

Write-Host "Close games and the stress page so the GPU is idle, then press Enter." -ForegroundColor Yellow
Read-Host | Out-Null
try {
    Run "baseline: restore originals" @("-m", "loqsmith", "restore", "--force")
    Limits "baseline (Balanced)"

    Run "enter Custom mode only"      @("-m", "loqsmith", "mode", "set", "custom", "--force")
    Limits "Custom mode, firmware defaults"

    Run "set gpu_tgp 65"              @("-m", "loqsmith", "tune", "set", "gpu_tgp", "65", "--force")
    Limits "gpu_tgp 65"

    Run "set gpu_tgp 55"              @("-m", "loqsmith", "tune", "set", "gpu_tgp", "55", "--force")
    Limits "gpu_tgp 55"

    Run "set gpu_tgp 50 + gpu_boost 15" @("-m", "loqsmith", "tune", "set", "gpu_tgp", "50", "--force")
    Run "set gpu_boost 15"            @("-m", "loqsmith", "tune", "set", "gpu_boost", "15", "--force")
    Limits "gpu_tgp 50 + gpu_boost 15"

    Run "Performance mode"            @("-m", "loqsmith", "mode", "set", "performance", "--force")
    Limits "Performance mode (firmware preset)"

    Run "Quiet mode"                  @("-m", "loqsmith", "mode", "set", "quiet", "--force")
    Limits "Quiet mode (firmware preset)"
}
finally {
    Run "restore"                     @("-m", "loqsmith", "restore", "--force")
    Limits "after restore"
    Run "journal"                     @("-m", "loqsmith", "journal", "-n", "14")
    Write-Host "`nDone. Saved $log. Settings restored." -ForegroundColor Green
}
