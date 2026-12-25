# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
#
# install_service.ps1 - install (or update) the LOQsmith service. Run once from a
# PowerShell inside the LOQsmith folder (Windows asks for admin rights itself); run again
# after changing the code or after updating Python or pywin32.
#
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_service.ps1
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_service.ps1 -NoAutostart
#   ... -PresentMon C:\path\PresentMon-2.6.1-x64.exe     (no internet: use this copy)
#
# What it does:
#  1. builds the new install in C:\Program Files\LOQsmith.new: the loqsmith package plus
#     the service's OWN copy of Python with pywin32 (scripts\build_runtime.py). Only
#     admins can write under Program Files, so a normal program cannot change the code
#     or the interpreter the service runs, not even while it is being built.
#  2. checks that copy works BEFORE touching the running service; on failure nothing
#     changes. Then it fetches Intel's PresentMon (MIT licence) for the FPS counter: one
#     pinned version from GitHub, kept only if its SHA-256 matches. Without it everything
#     else still works.
#  3. creates C:\ProgramData\LOQsmith for the journal/snapshot, writable only by
#     SYSTEM and Administrators (users can read it), and moves your existing history in
#  4. stops the old service and swaps in the new install
#  5. registers a scheduled task that starts the service as SYSTEM at boot
#  6. (unless -NoAutostart) starts the tray app at login as YOU, without admin
#  7. asks the service whether it answers, reads the firmware, and is protected
param([switch]$NoAutostart, [string]$PresentMon, [switch]$Elevated)
$ErrorActionPreference = "Stop"

# In the admin window started below, keep the window open after an error so it can be read.
trap {
    Write-Host "`nERROR: $($_.Exception.Message)" -ForegroundColor Red
    if ($Elevated) { Read-Host "`nPress Enter to close this window" | Out-Null }
    exit 10
}

# Windows PowerShell 5.1 turns any stderr output of a native program into a terminating
# error under "Stop"; run native tools (python, icacls) with "Continue" and check
# $LASTEXITCODE instead.
function Invoke-Native([scriptblock]$Block) {
    $saved = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $Block } finally { $ErrorActionPreference = $saved }
}

# The setup program keeps its versions here. This script would delete them, but leave their
# entry in Windows' list of installed apps.
if (Test-Path (Join-Path $env:ProgramFiles "LOQsmith\versions")) {
    throw "LOQsmith was installed with its setup program. Update it with a newer setup program, or first uninstall it in Settings > Apps > Installed apps."
}

# Started from a normal PowerShell: ask Windows for admin rights (its usual Yes/No prompt)
# and run this script again in a new admin window. This window waits for the result.
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    if ($Elevated) { throw "Windows did not give this window administrator rights." }
    Write-Host "Installing the LOQsmith service needs administrator rights. Windows will ask you now;"
    Write-Host "it then runs in a new window."
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Elevated")
    if ($NoAutostart) { $argList += "-NoAutostart" }
    if ($PresentMon) {
        # the admin window starts in another folder, so pass the full path
        if (-not (Test-Path -LiteralPath $PresentMon -PathType Leaf)) { throw "No such file: $PresentMon" }
        $argList += @("-PresentMon", "`"$((Resolve-Path -LiteralPath $PresentMon).ProviderPath)`"")
    }
    try {
        $proc = Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $argList `
            -Verb RunAs -Wait -PassThru
    } catch {
        Write-Host "Nothing changed: Windows did not get administrator approval." -ForegroundColor Yellow
        exit 1
    }
    switch ($proc.ExitCode) {
        0       { Write-Host "Done: the service is installed and passed its check." -ForegroundColor Green
                  Write-Host "Quit any running tray app, then start it WITHOUT admin:  .\loqsmith-tray" }
        3       { Write-Host "Installed, with a warning: read the yellow text in the other window." -ForegroundColor Yellow }
        10      { Write-Host "The install did not finish; the other window showed why. Nothing was half-changed." -ForegroundColor Yellow }
        default { Write-Host "Installed, but the service did not pass its check; the other window showed why." -ForegroundColor Yellow
                  Write-Host "Log: $env:ProgramData\LOQsmith\service.log" }
    }
    exit $proc.ExitCode
}
$repo  = Split-Path $PSScriptRoot -Parent
$dest  = Join-Path $env:ProgramFiles "LOQsmith"
$stage = Join-Path $env:ProgramFiles "LOQsmith.new"
$state = Join-Path $env:ProgramData "LOQsmith"
$task  = "LOQsmith Service"

# --- 1. your Python: only used to build the service's own copy ------------------------
$py = (Invoke-Native { & python -c "import sys; print(sys.executable)" }).Trim()
Invoke-Native { & $py -c "import win32pipe, win32security" 2>&1 | Out-Null }
if ($LASTEXITCODE -ne 0) { throw "pywin32 is missing: run  pip install -r requirements.txt  first." }
Write-Host "Your Python: $py"

if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item -Recurse (Join-Path $repo "loqsmith") (Join-Path $stage "loqsmith")
Copy-Item (Join-Path $repo "service_bin\run_service.py") $stage
Get-ChildItem $stage -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
# (no -I here: pywin32 may live in your user site-packages, and this runs as you anyway)
$out = Invoke-Native { & $py (Join-Path $PSScriptRoot "build_runtime.py") (Join-Path $stage "runtime") 2>&1 }
if ($LASTEXITCODE -ne 0) {
    Remove-Item -Recurse -Force $stage
    throw "Could not copy Python for the service; nothing was changed.`n$($out -join "`n")"
}
$out | ForEach-Object { Write-Host $_ }

# --- 2. prove the copy works on its own before touching the running service ------------
# -B everywhere an admin runs this Python: no .pyc files created by your account (which,
# depending on Windows' default-owner policy, could end up owned by you)
$rtpy  = Join-Path $stage "runtime\python.exe"
$probe = "import os, sys; os.environ['LOQSMITH_STATE_DIR'] = r'$state'; sys.path.insert(0, r'$stage'); " +
         "import pythoncom, pywintypes, win32api, win32com.client, win32con, win32event, win32file, win32pipe, win32security, win32service; " +
         "import loqsmith.devices, loqsmith.display, loqsmith.energy, loqsmith.framerate, loqsmith.integrity, loqsmith.machine, loqsmith.ops, loqsmith.vantage, loqsmith.service.__main__, loqsmith.service.check, loqsmith.service.pipe, loqsmith.service.protocol; " +
         "assert os.path.normcase(sys.prefix) == os.path.normcase(r'$stage\runtime'), 'runs from ' + sys.prefix; " +
         "print('Copy works on its own:', sys.prefix)"
$out = Invoke-Native { & $rtpy -I -B -c $probe 2>&1 }
if ($LASTEXITCODE -ne 0) {
    Remove-Item -Recurse -Force $stage
    throw "The service's copy of Python failed its check; nothing was changed.`n$($out -join "`n")"
}
$out | ForEach-Object { Write-Host $_ }

# PresentMon for the FPS counter. The address and SHA-256 come from the staged code
# (loqsmith\framerate.py), the only place they are written down. The file is hashed where
# it will stay, inside Program Files, so nothing can swap it after the check. Any problem
# here is only a warning: the service works without it.
$pmDir = Join-Path $stage "tools"
$pmExe = Join-Path $pmDir "PresentMon.exe"
$pmNew = Join-Path $pmDir "PresentMon.unchecked"
try {
    $ask = "import sys; sys.path.insert(0, r'$stage'); from loqsmith import framerate as f; print(f.URL); print(f.SHA256)"
    $pin = @(Invoke-Native { & $rtpy -I -B -c $ask 2>&1 } | ForEach-Object { "$_".Trim() })
    if ($LASTEXITCODE -ne 0 -or $pin.Count -ne 2) { throw "could not read which version to use: $pin" }
    New-Item -ItemType Directory -Force $pmDir | Out-Null
    $have = Join-Path $dest "tools\PresentMon.exe"
    if ($PresentMon) {
        $from = $PresentMon
        Copy-Item -LiteralPath $PresentMon $pmNew
    } elseif ((Test-Path $have) -and (Get-FileHash $have -Algorithm SHA256).Hash -eq $pin[1]) {
        $from = "already installed"
        Copy-Item $have $pmNew
    } else {
        $from = $pin[0]
        Write-Host "Downloading PresentMon (about 1 MB): $from"
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = "SilentlyContinue"       # the progress bar makes 5.1 very slow
        Invoke-WebRequest -Uri $from -OutFile $pmNew -UseBasicParsing -TimeoutSec 60
    }
    $got = (Get-FileHash $pmNew -Algorithm SHA256).Hash
    if ($got -ne $pin[1]) { throw "the file from $from is not the pinned release (SHA-256 $got)" }
    Move-Item $pmNew $pmExe
    Write-Host "PresentMon: verified ($from)"
} catch {
    if (Test-Path $pmDir) { Remove-Item -Recurse -Force $pmDir }
    Write-Host "No FPS counter for now: $($_.Exception.Message)" -ForegroundColor Yellow
    Write-Host "Everything else is installed as usual. Run this script again to retry." -ForegroundColor Yellow
}

# Every file takes Program Files' rules (admins write, users read), whatever it had
# before, and belongs to Administrators: an owner can always rewrite permissions, so a
# file owned by your own account would let a normal program unlock it again.
Invoke-Native { & icacls $stage /reset /T /Q 2>&1 | Out-Null }
Invoke-Native { & icacls $stage /setowner "*S-1-5-32-544" /T /C /Q 2>&1 | Out-Null }
if ($LASTEXITCODE -ne 0) { Remove-Item -Recurse -Force $stage; throw "Could not set the owner of $stage; nothing was changed." }

# --- 3. locked-down state folder -------------------------------------------------------
# SYSTEM + Administrators full control, Users read-only, nothing inherited from ProgramData
$acl = @("/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-32-545:(OI)(CI)RX")
New-Item -ItemType Directory -Force $state | Out-Null
Invoke-Native { & icacls $state @acl 2>&1 | Out-Null }
$old = Join-Path $env:LOCALAPPDATA "LOQsmith"
foreach ($f in "snapshot.json", "fan_format.json", "journal.jsonl") {
    $src = Join-Path $old $f; $dst = Join-Path $state $f
    if ((Test-Path $src) -and -not (Test-Path $dst)) { Copy-Item $src $dst; Write-Host "Moved:  $f" }
}
Invoke-Native { & icacls (Join-Path $state "*") /reset /Q 2>&1 | Out-Null }   # files take the folder's rules
Invoke-Native { & icacls $state /setowner "*S-1-5-32-544" /T /C /Q 2>&1 | Out-Null }   # see above
Write-Host "State:  $state (users: read-only)"

# --- 4. stop the old service and swap in the new install --------------------------------
$hadTask = [bool](Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)
if ($hadTask) { Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue }
# wait for the old service process to exit (it has the old Python's files open)
$deadline = (Get-Date).AddSeconds(10)
do {
    $procs = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*run_service.py*" })
    if ($procs.Count -eq 0) { break }
    Start-Sleep -Milliseconds 500
} while ((Get-Date) -lt $deadline)
foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
if ($procs.Count) { Start-Sleep -Seconds 1 }
# PresentMon ends with the service; make sure, because a running one locks its file. Only
# ours (matched by its full path), and then the event-tracing session it leaves behind.
Get-CimInstance Win32_Process -Filter "Name='PresentMon.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -eq (Join-Path $dest "tools\PresentMon.exe") } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Invoke-Native { & "$env:SystemRoot\System32\logman.exe" stop LOQsmith_FPS -ets 2>&1 | Out-Null }
try {
    if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
    Rename-Item $stage "LOQsmith"
} catch {
    if ($hadTask -and (Test-Path $dest)) { Start-ScheduledTask -TaskName $task }
    throw "Could not replace $dest (is a window or terminal open in it?): $_"
}
Write-Host "Code + Python: $dest"

# --- 5. scheduled task: SYSTEM, at boot, restart on failure ----------------------------
$pyw       = Join-Path $dest "runtime\pythonw.exe"
$action    = New-ScheduledTaskAction -Execute $pyw -Argument "-I `"$dest\run_service.py`"" -WorkingDirectory $dest
$trigger   = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
# Priority 4 is normal. Without it a task gets 7, below normal, and hardly runs on a busy PC.
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew -Priority 4
Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description "LOQsmith hardware service (the only part of LOQsmith with admin rights)" -Force | Out-Null
Start-ScheduledTask -TaskName $task
Write-Host "Task:   '$task' (runs as SYSTEM at boot, with its own Python)"

# --- 6. tray app at login, as the normal user ------------------------------------------
$startup = Join-Path ([Environment]::GetFolderPath("Startup")) "LOQsmith.lnk"
if (-not $NoAutostart) {
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut($startup)
    $lnk.TargetPath = Join-Path $repo "loqsmith-tray.cmd"
    $lnk.WorkingDirectory = $repo
    $lnk.WindowStyle = 7   # minimised: no console flash
    $lnk.Save()
    Write-Host "Login:  tray app starts at login (no admin): $startup"
}

# --- 7. does it answer, read the firmware, and is it protected? ------------------------
Start-Sleep -Seconds 3
$check = "import os, sys; os.environ['LOQSMITH_STATE_DIR'] = r'$state'; sys.path.insert(0, r'$dest'); " +
         "from loqsmith.service.check import main; sys.exit(main())"
$out  = Invoke-Native { & (Join-Path $dest "runtime\python.exe") -I -B -c $check 2>&1 }
$code = $LASTEXITCODE
if ($code -eq 0) {
    Write-Host "`nService is running:" -ForegroundColor Green
    $out | ForEach-Object { Write-Host "  $_" -ForegroundColor Green }
    Write-Host "Quit any running tray app, then start it WITHOUT admin:  .\loqsmith-tray"
} elseif ($code -eq 3) {
    Write-Host "`nService is running, but read the warning:" -ForegroundColor Yellow
    $out | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
} else {
    Write-Host "`nService check failed. Log: $state\service.log" -ForegroundColor Yellow
    $out | ForEach-Object { Write-Host "  $_" }
}
if ($Elevated) { Read-Host "`nPress Enter to close this window" | Out-Null }
exit $code
