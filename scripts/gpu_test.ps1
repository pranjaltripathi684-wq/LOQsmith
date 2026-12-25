# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# gpu_test.ps1 - does the GPU TGP setting change real power draw?
# Before running: open tools\gpu_stress.html and check it says NVIDIA in green.
# Keep the laptop plugged in. Takes about 75 seconds. Restores everything at the end.
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\gpu_test.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\gpu_test_log.txt"
"LOQsmith GPU TGP test  $(Get-Date -Format s)" | Out-File $log -Encoding utf8
$ac = (Get-CimInstance -ClassName BatteryStatus -Namespace root\WMI -ErrorAction SilentlyContinue | Select-Object -First 1).PowerOnline
"Plugged in: $ac" | Out-File $log -Append -Encoding utf8
if ($ac -eq $false) { Write-Host "Warning: on battery - GPU power is capped, plug in for a fair test." -ForegroundColor Yellow }

function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    "`n===== $label =====" | Out-File $log -Append -Encoding utf8
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}

try {
    Run "baseline: restore originals"  @("-m", "loqsmith", "restore", "--force")
    Run "status"                       @("-m", "loqsmith", "status")
    Run "A: default 50 W, 30 s"     @("-m", "loqsmith", "sensors", "--watch", "1", "--count", "30")
    Run "set gpu_tgp 65"               @("-m", "loqsmith", "tune", "set", "gpu_tgp", "65", "--force")
    Run "B: gpu_tgp 65, 30 s"          @("-m", "loqsmith", "sensors", "--watch", "1", "--count", "30")
}
finally {
    Run "restore"                      @("-m", "loqsmith", "restore", "--force")
    Run "after restore: status"        @("-m", "loqsmith", "status")
    Run "journal"                      @("-m", "loqsmith", "journal", "-n", "10")
    Write-Host "`nDone. Saved $log. Settings restored - you can close the stress page."
}
