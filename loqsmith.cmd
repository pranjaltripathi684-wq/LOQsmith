@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 Pranjal Tripathi
rem LOQsmith launcher: lets you type  .\loqsmith status  from this folder.
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
python -m loqsmith %*
