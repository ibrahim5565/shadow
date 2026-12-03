@echo off
title Aegis-Gold Safe Start
cd /d "%~dp0"
set "PYTHON_EXE=python"
if exist "%~dp0.venv_cuda\Scripts\python.exe" set "PYTHON_EXE=%~dp0.venv_cuda\Scripts\python.exe"
echo Starting the reviewed Aegis entry point once. No restart loop is enabled.
"%PYTHON_EXE%" "%~dp0start_aegis.py"
echo Aegis stopped. It will not restart automatically.
pause
