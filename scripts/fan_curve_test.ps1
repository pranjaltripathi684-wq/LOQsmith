# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# fan_curve_test.ps1 - does a custom fan curve really change the fans?
# Applies the "max" preset (every point at 4800 RPM) for 30 s - you should HEAR the fans
# spin up - then the "cool" preset, then restores Lenovo's curve and your original mode.
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\fan_curve_test.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\fan_curve_test_log.txt"
"LOQsmith fan curve test  $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    "`n===== $label =====" | Out-File $log -Append -Encoding utf8
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}

try {
    Run "fan show (before)"   @("-m", "loqsmith", "fan", "show")
    Run "fan preset max"      @("-m", "loqsmith", "fan", "preset", "max", "--force")
    Write-Host ">>> Listen: the fans should spin up to full speed within ~15 s <<<" -ForegroundColor Yellow
    Run "sensors under max curve, 30 s" @("-m", "loqsmith", "sensors", "--watch", "1", "--count", "30", "--no-gpu")
    Run "fan preset cool"     @("-m", "loqsmith", "fan", "preset", "cool", "--force")
    Run "sensors under cool curve, 20 s" @("-m", "loqsmith", "sensors", "--watch", "1", "--count", "20", "--no-gpu")
}
finally {
    Run "restore"             @("-m", "loqsmith", "restore", "--force")
    Run "fan show (after)"    @("-m", "loqsmith", "fan", "show")
    Run "journal"             @("-m", "loqsmith", "journal", "-n", "8")
    Write-Host "`nDone. Saved $log. Lenovo's fan curve and your mode are restored." -ForegroundColor Green
}
