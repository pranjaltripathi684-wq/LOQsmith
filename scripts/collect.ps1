# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# collect.ps1 - runs the read-only loqsmith checks and saves everything to run_log.txt
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\collect.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\run_log.txt"
"LOQsmith run log  $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    "`n===== $label =====" | Out-File $log -Append -Encoding utf8
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}

Run "status"   @("-m", "loqsmith", "status")
Run "features" @("-m", "loqsmith", "features")
Run "sensors"  @("-m", "loqsmith", "sensors")
Write-Host ""
Write-Host ">>> For the next 20 seconds, press Fn+Q 3-4 times (pause ~3 s between presses) <<<" -ForegroundColor Yellow
Run "watch (Fn+Q)" @("-m", "loqsmith", "watch", "--seconds", "20")
Run "journal"  @("-m", "loqsmith", "journal")

$j = Join-Path $env:LOCALAPPDATA "LOQsmith\journal.jsonl"
if (Test-Path $j) { Copy-Item $j (Join-Path $root "logs") -Force }
Write-Host "`nDone. Saved $log - nothing was changed on the hardware."
