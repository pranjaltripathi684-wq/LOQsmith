@echo off
rem LOQsmith launcher: lets you type  .\loqsmith status  from this folder.
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
python -m loqsmith %*
