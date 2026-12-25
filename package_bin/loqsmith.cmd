@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 Pranjal Tripathi
rem The loqsmith command, run by the package's own Python.
"%~dp0runtime\python.exe" -I "%~dp0run_cli.py" %*
