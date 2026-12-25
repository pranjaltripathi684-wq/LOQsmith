@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 Pranjal Tripathi
rem Start the LOQsmith tray app without a console window.
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw -m loqsmith.gui %*) || (start "" python -m loqsmith.gui %*)
