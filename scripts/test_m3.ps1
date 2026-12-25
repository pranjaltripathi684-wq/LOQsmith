# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# test_m3.ps1 - one small, reversible Custom-mode test on real hardware.
# Changes GPU TGP 50 -> 55 W (firmware allows 50/55/60/65), reads it back,
# then restores everything. All output goes to m3_log.txt.
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\test_m3.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\m3_log.txt"
"LOQsmith M3 test  $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    "`n===== $label =====" | Out-File $log -Append -Encoding utf8
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}

Run "before: status"            @("-m", "loqsmith", "status")
Run "before: tune list"         @("-m", "loqsmith", "tune", "list")
Run "set without --force (expect BLOCKED while Vantage runs)" @("-m", "loqsmith", "tune", "set", "gpu_tgp", "55")
Run "invalid value (expect BLOCKED, not allowed)"            @("-m", "loqsmith", "tune", "set", "gpu_tgp", "62")
Run "set gpu_tgp 55 --force"    @("-m", "loqsmith", "tune", "set", "gpu_tgp", "55", "--force")
Run "after set: tune list"      @("-m", "loqsmith", "tune", "list")
Run "sensors"                   @("-m", "loqsmith", "sensors")
Run "restore --force"           @("-m", "loqsmith", "restore", "--force")
Run "after restore: status"     @("-m", "loqsmith", "status")
Run "after restore: tune list"  @("-m", "loqsmith", "tune", "list")
Run "journal"                   @("-m", "loqsmith", "journal", "-n", "30")
Write-Host "`nDone. Saved $log. Your laptop is back to its original mode and values."
