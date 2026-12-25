# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# uninstall_service.ps1 - remove the LOQsmith service (Windows asks for admin rights).
#   powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_service.ps1 [-RemoveData]
# Removes the service, its code and its copy of Python from Program Files.
# Keeps C:\ProgramData\LOQsmith (journal, snapshot) unless -RemoveData is given.
param([switch]$RemoveData, [switch]$Elevated)
$ErrorActionPreference = "Stop"

# In the admin window started below, keep the window open after an error so it can be read.
trap {
    Write-Host "`nERROR: $($_.Exception.Message)" -ForegroundColor Red
    if ($Elevated) { Read-Host "`nPress Enter to close this window" | Out-Null }
    exit 10
}

if (Test-Path (Join-Path $env:ProgramFiles "LOQsmith\versions")) {
    throw "LOQsmith was installed with its setup program. Uninstall it in Settings > Apps > Installed apps."
}

# Started from a normal PowerShell: ask Windows for admin rights (its usual Yes/No prompt)
# and run this script again in a new admin window. This window waits for the result.
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    if ($Elevated) { throw "Windows did not give this window administrator rights." }
    Write-Host "Removing the LOQsmith service needs administrator rights. Windows will ask you now;"
    Write-Host "it then runs in a new window."
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Elevated")
    if ($RemoveData) { $argList += "-RemoveData" }
    try {
        $proc = Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $argList `
            -Verb RunAs -Wait -PassThru
    } catch {
        Write-Host "Nothing changed: Windows did not get administrator approval." -ForegroundColor Yellow
        exit 1
    }
    if ($proc.ExitCode -eq 0) { Write-Host "Done: the LOQsmith service is removed." -ForegroundColor Green }
    else { Write-Host "Not finished; the other window showed why." -ForegroundColor Yellow }
    exit $proc.ExitCode
}
$task = "LOQsmith Service"
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $task -Confirm:$false
    Write-Host "Removed task '$task'"
}
# the service process keeps its Python's files open until it exits
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*run_service.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
# PresentMon (FPS counter) ends with the service; make sure. Only ours, matched by its full
# path, and then the event-tracing session it leaves behind.
Get-CimInstance Win32_Process -Filter "Name='PresentMon.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -eq (Join-Path $env:ProgramFiles "LOQsmith\tools\PresentMon.exe") } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$ErrorActionPreference = "Continue"    # logman says so on stderr when there is no session
& "$env:SystemRoot\System32\logman.exe" stop LOQsmith_FPS -ets 2>&1 | Out-Null
$ErrorActionPreference = "Stop"
# If LOQsmith paused Lenovo Vantage, give its services back their original settings.
# Only these two names are ever touched, whatever the record says.
$record = Join-Path $env:ProgramData "LOQsmith\vantage_paused.json"
if (Test-Path $record) {
    $allowed = @("LenovoVantageService", "ImControllerService")
    $types   = @{ 2 = "Automatic"; 3 = "Manual"; 4 = "Disabled" }
    $data = Get-Content $record -Raw | ConvertFrom-Json
    foreach ($p in $data.services.PSObject.Properties) {
        $name = $p.Name; $orig = $p.Value; $start = [int]$orig.start
        if (($allowed -notcontains $name) -or ($start -notin 2, 3, 4)) { continue }
        if (-not (Get-Service -Name $name -ErrorAction SilentlyContinue)) { continue }
        if ($start -eq 2 -and $orig.delayed) {
            & sc.exe config $name start= delayed-auto | Out-Null
        } else {
            Set-Service -Name $name -StartupType $types[$start]
        }
        if ($orig.running) { Start-Service -Name $name -ErrorAction SilentlyContinue }
        Write-Host "Resumed Lenovo Vantage service $name ($($types[$start]))"
    }
    Remove-Item $record -Force
}
foreach ($name in "LOQsmith", "LOQsmith.new") {
    $dir = Join-Path $env:ProgramFiles $name
    if (Test-Path $dir) { Remove-Item -Recurse -Force $dir; Write-Host "Removed $dir" }
}
$startup = Join-Path ([Environment]::GetFolderPath("Startup")) "LOQsmith.lnk"
if (Test-Path $startup) { Remove-Item $startup; Write-Host "Removed login shortcut" }
if ($RemoveData) {
    $state = Join-Path $env:ProgramData "LOQsmith"
    if (Test-Path $state) { Remove-Item -Recurse -Force $state; Write-Host "Removed $state" }
}
Write-Host "Done. LOQsmith can still run directly as administrator."
if ($Elevated) { Read-Host "`nPress Enter to close this window" | Out-Null }
exit 0
