# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# fan_test.ps1 - read the fan tables, then verify the write format without changing fan behaviour.
# `fan verify` writes back exactly the values it just read and checks nothing changed.
# Restores your original mode at the end. Takes about 20 seconds.
# Usage (admin PowerShell, inside the LOQsmith folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\fan_test.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\fan_test_log.txt"
"LOQsmith fan test  $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Run($label, [string[]]$cmdArgs) {
    Write-Host "Running: $label"
    "`n===== $label =====" | Out-File $log -Append -Encoding utf8
    & python @cmdArgs 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}

try {
    Run "status"                  @("-m", "loqsmith", "status")
    Run "fan show (current mode)" @("-m", "loqsmith", "fan", "show")
    Run "fan verify"              @("-m", "loqsmith", "fan", "verify", "--force")
    Run "fan show (after verify)" @("-m", "loqsmith", "fan", "show")
}
finally {
    Run "restore"                 @("-m", "loqsmith", "restore", "--force")
    Run "status after restore"    @("-m", "loqsmith", "status")
    Run "journal"                 @("-m", "loqsmith", "journal", "-n", "8")
    Write-Host "`nDone. Saved $log." -ForegroundColor Green
}
