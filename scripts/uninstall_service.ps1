# uninstall_service.ps1 - remove the LOQsmith service (admin PowerShell).
#   powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_service.ps1 [-RemoveData]
# Removes the service, its code and its copy of Python from Program Files.
# Keeps C:\ProgramData\LOQsmith (journal, snapshot) unless -RemoveData is given.
param([switch]$RemoveData)
$ErrorActionPreference = "Stop"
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
