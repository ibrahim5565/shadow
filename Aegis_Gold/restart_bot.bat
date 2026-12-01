@echo off
title Aegis-Gold Manual Start
cd /d "%~dp0"
set "PYTHON_EXE=python"
if exist "%~dp0.venv_cuda\Scripts\python.exe" set "PYTHON_EXE=%~dp0.venv_cuda\Scripts\python.exe"
echo This script does not kill all Python processes or force-restart Aegis.
echo Starting the reviewed entry point once.
"%PYTHON_EXE%" "%~dp0start_aegis.py"
echo Aegis stopped. Manual review is required before restarting.
pause
