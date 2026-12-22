@echo off
rem The loqsmith command, run by the package's own Python.
"%~dp0runtime\python.exe" -I "%~dp0run_cli.py" %*
