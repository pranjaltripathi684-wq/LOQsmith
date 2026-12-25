# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# gpu_test2.ps1 - does the firmware only accept a TGP change while the GPU is idle?
# Sets gpu_tgp 65 with the GPU idle, THEN starts the stress page and measures.
# If power rises above ~60 W (towards 65 + 10 boost = 75 W), the change works
# when made at idle. Restores everything at the end. Keep the laptop plugged in.
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\gpu_test2.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\gpu_test2_log.txt"
"LOQsmith GPU TGP test 2 (set at idle)  $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    "`n===== $label =====" | Out-File $log -Append -Encoding utf8
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}

Write-Host "Close every gpu_stress.html tab and any game, then press Enter." -ForegroundColor Yellow
Read-Host | Out-Null
try {
    Run "baseline: restore originals"   @("-m", "loqsmith", "restore", "--force")
    Write-Host "Waiting 15 s for the GPU to go idle..."
    Start-Sleep -Seconds 15
    Run "idle check, 3 s"               @("-m", "loqsmith", "sensors", "--watch", "1", "--count", "3")
    Run "set gpu_tgp 65 while idle"     @("-m", "loqsmith", "tune", "set", "gpu_tgp", "65", "--force")
    Run "tune list after set"           @("-m", "loqsmith", "tune", "list")
    Write-Host "Opening the stress page in your browser..." -ForegroundColor Yellow
    Start-Process (Join-Path $root "tools\gpu_stress.html")
    Run "under load, 40 s"              @("-m", "loqsmith", "sensors", "--watch", "1", "--count", "40")
    Run "tune list after load"          @("-m", "loqsmith", "tune", "list")
}
finally {
    Run "restore"                       @("-m", "loqsmith", "restore", "--force")
    Run "journal"                       @("-m", "loqsmith", "journal", "-n", "8")
    Write-Host "`nDone. Saved $log. Settings restored - close the stress page tab now." -ForegroundColor Green
}
